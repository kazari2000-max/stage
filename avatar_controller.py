"""
AvatarController - ESP32 VGA アバター制御モジュール

ESP32に接続されたVGAモニタ上に顔を描画し、
音量に応じたリップシンク（口パク）と瞬きを行う。

カラースキーム (3bit color):
  0: Black, 1: Blue, 2: Green, 3: Cyan
  4: Red,   5: Magenta, 6: Yellow, 7: White
"""

import serial


# リップシンク感度パラメータ（調整用）
NOISE_GATE = 300      # この値以下の音量は無視
NORMALIZE_BASE = 4500  # 正規化の基準値（大きいほど鈍感）
EXPONENT = 1.8         # 指数カーブ（小さいほど鈍感）


class AvatarController:
    """ESP32シリアル通信によるアバター描画制御"""

    def __init__(self, port: str, baud: int = 115200, 
                 bg_color: int = 7, fg_color: int = 0):
        """
        Args:
            port: COMポート番号 (例: 'COM6')
            baud: ボーレート (デフォルト: 115200)
            bg_color: 背景色 (7=白, 0=黒)
            fg_color: 描画色 (0=黒, 7=白)
        """
        self.port = port
        self.bg_color = bg_color
        self.fg_color = fg_color
        self.ser = None
        self.last_mouth_height = 0

        try:
            self.ser = serial.Serial(port, baud, timeout=0.1)
            print(f"✅ ESP32 Connected on {port}")
        except Exception as e:
            print(f"⚠️ Serial Error on {port}: {e}")
            self.ser = None

    def send_cmd(self, cmd: str):
        """ESP32へコマンド送信"""
        if self.ser and self.ser.is_open:
            self.ser.write(f"{cmd}\n".encode('ascii'))

    def draw_eyes(self, is_open: bool = True):
        """
        目の描画（開閉コントロール）
        
        Args:
            is_open: True=開いた目, False=閉じた目（線）
        """
        # 目の座標設定
        left_x, right_x = 80, 210
        eye_y = 80
        eye_w, eye_h = 30, 60
        
        # 1. 目のエリアを背景色で消す
        self.send_cmd(f"RCT,{left_x},{eye_y},{eye_w},{eye_h},{self.bg_color}")
        self.send_cmd(f"RCT,{right_x},{eye_y},{eye_w},{eye_h},{self.bg_color}")
        
        if is_open:
            # 開いている目：描画色の長方形
            self.send_cmd(f"RCT,{left_x},{eye_y},{eye_w},{eye_h},{self.fg_color}")
            self.send_cmd(f"RCT,{right_x},{eye_y},{eye_w},{eye_h},{self.fg_color}")
        else:
            # 閉じている目：細い線（中央付近に描画）
            closed_h = 6  # 線の太さ
            closed_y = eye_y + (eye_h // 2) - (closed_h // 2)
            self.send_cmd(f"RCT,{left_x},{closed_y},{eye_w},{closed_h},{self.fg_color}")
            self.send_cmd(f"RCT,{right_x},{closed_y},{eye_w},{closed_h},{self.fg_color}")

    def draw_face_base(self):
        """基本の顔を描画 (起動時やリセット時)"""
        # 全画面を背景色でクリア
        self.send_cmd(f"CLS,{self.bg_color}")
        # 目を描画（開く）
        self.draw_eyes(is_open=True)
        # 口の初期状態（閉じた線）
        self.send_cmd(f"RCT,110,180,100,10,{self.fg_color}")

    def update_mouth(self, volume_level: float):
        """
        音量(0.0-1.0)に応じて口を描画
        口は中央固定で上下に開く方式
        
        Args:
            volume_level: 0.0〜1.0の音量レベル
        """
        mouth_x = 110
        mouth_w = 100
        center_y = 185  # 口の中心Y座標
        min_h = 10      # 最小高さ（閉じた状態）
        max_h = 80      # 最大高さ（全開）
        
        # 高さの計算
        current_h = int(min_h + (max_h - min_h) * volume_level)
        
        # 通信量削減: 変化が小さいなら送らない
        if abs(self.last_mouth_height - current_h) < 3:
            return

        # 描画更新:
        # 1. 古い口を背景色で消す (最大サイズより少し大きく消す)
        erase_y = center_y - (max_h // 2)
        self.send_cmd(f"RCT,{mouth_x},{erase_y},{mouth_w},{max_h + 4},{self.bg_color}")
        
        # 2. 新しい口を描画色で描く
        draw_y = center_y - (current_h // 2)
        self.send_cmd(f"RCT,{mouth_x},{draw_y},{mouth_w},{current_h},{self.fg_color}")
        
        self.last_mouth_height = current_h

    def close_mouth(self):
        """口を閉じる（発話終了時）"""
        self.update_mouth(0.0)

    def close(self):
        """シリアル接続を閉じる"""
        if self.ser and self.ser.is_open:
            self.close_mouth()
            self.ser.close()
            print(f"🔌 ESP32 Disconnected: {self.port}")


def calculate_lip_sync_volume(rms: float) -> float:
    """
    RMS音量からリップシンク用の正規化音量を計算
    
    Args:
        rms: 生のRMS音量値
        
    Returns:
        0.0〜1.0の正規化音量
    """
    import numpy as np
    
    # NaN対策
    if np.isnan(rms):
        rms = 0.0
    
    # ノイズゲート
    if rms < NOISE_GATE:
        rms = 0.0
    
    # 正規化
    raw_vol = min(rms / NORMALIZE_BASE, 1.0)
    
    # 指数関数カーブ
    exp_vol = raw_vol ** EXPONENT
    
    return exp_vol
