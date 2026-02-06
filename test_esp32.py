"""
ESP32 接続テストスクリプト（新描画モデル対応）

各ESP32との接続を個別に確認し、描画テスト（目・口・瞬き）を行います。
"""

import serial
import time
import sys


def test_esp32(port: str, name: str, bg_color: int = 7, fg_color: int = 0):
    """
    指定ポートのESP32に接続し、描画テストを実行
    
    Args:
        port: COMポート
        name: デバイス名
        bg_color: 背景色 (7=白, 0=黒)
        fg_color: 描画色 (0=黒, 7=白)
    """
    print(f"\n{'='*50}")
    print(f"テスト: {name} ({port})")
    print(f"カラースキーム: 背景={bg_color}, 描画={fg_color}")
    print('='*50)
    
    try:
        ser = serial.Serial(port, 115200, timeout=1)
        print(f"✅ 接続成功: {port}")
        time.sleep(0.5)
        
        # テスト1: 画面クリア
        print("  [1] 画面クリア...")
        ser.write(f"CLS,{bg_color}\n".encode('ascii'))
        time.sleep(0.3)
        
        # テスト2: 目を描画（長方形）
        print("  [2] 目を描画（開いた状態）...")
        left_x, right_x = 80, 210
        eye_y = 80
        eye_w, eye_h = 30, 60
        ser.write(f"RCT,{left_x},{eye_y},{eye_w},{eye_h},{fg_color}\n".encode('ascii'))
        ser.write(f"RCT,{right_x},{eye_y},{eye_w},{eye_h},{fg_color}\n".encode('ascii'))
        time.sleep(0.5)
        
        # テスト3: 口を描画（最小）
        print("  [3] 口を描画（閉じた状態）...")
        ser.write(f"RCT,110,180,100,10,{fg_color}\n".encode('ascii'))
        time.sleep(0.5)
        
        # テスト4: 瞬きテスト
        print("  [4] 瞬きテスト...")
        for i in range(2):
            # 閉じる
            ser.write(f"RCT,{left_x},{eye_y},{eye_w},{eye_h},{bg_color}\n".encode('ascii'))
            ser.write(f"RCT,{right_x},{eye_y},{eye_w},{eye_h},{bg_color}\n".encode('ascii'))
            closed_h = 6
            closed_y = eye_y + (eye_h // 2) - (closed_h // 2)
            ser.write(f"RCT,{left_x},{closed_y},{eye_w},{closed_h},{fg_color}\n".encode('ascii'))
            ser.write(f"RCT,{right_x},{closed_y},{eye_w},{closed_h},{fg_color}\n".encode('ascii'))
            time.sleep(0.15)
            # 開ける
            ser.write(f"RCT,{left_x},{eye_y},{eye_w},{eye_h},{bg_color}\n".encode('ascii'))
            ser.write(f"RCT,{right_x},{eye_y},{eye_w},{eye_h},{bg_color}\n".encode('ascii'))
            ser.write(f"RCT,{left_x},{eye_y},{eye_w},{eye_h},{fg_color}\n".encode('ascii'))
            ser.write(f"RCT,{right_x},{eye_y},{eye_w},{eye_h},{fg_color}\n".encode('ascii'))
            time.sleep(0.3)
        
        # テスト5: 口パクアニメーション
        print("  [5] 口パクテスト...")
        mouth_x = 110
        mouth_w = 100
        center_y = 185
        max_h = 80
        
        heights = [10, 40, 80, 40, 10]  # 閉→開→閉
        for h in heights:
            erase_y = center_y - (max_h // 2)
            ser.write(f"RCT,{mouth_x},{erase_y},{mouth_w},{max_h + 4},{bg_color}\n".encode('ascii'))
            draw_y = center_y - (h // 2)
            ser.write(f"RCT,{mouth_x},{draw_y},{mouth_w},{h},{fg_color}\n".encode('ascii'))
            time.sleep(0.2)
        
        print(f"✅ {name} のテスト完了!")
        ser.close()
        return True
        
    except serial.SerialException as e:
        print(f"❌ 接続失敗: {port}")
        print(f"   エラー: {e}")
        return False


def main():
    print("="*50)
    print(" ESP32 接続テスト（新描画モデル対応）")
    print("="*50)
    
    # テスト対象のポート
    ports = [
        ("COM6", "ESP32-A (コメンテーターA)", 7, 0),  # 白地黒
        ("COM7", "ESP32-B (コメンテーターB)", 0, 7),  # 黒地白
    ]
    
    # コマンドライン引数でポートを指定可能
    if len(sys.argv) > 1:
        port = sys.argv[1]
        # 2番目の引数でカラースキームを選択
        if len(sys.argv) > 2 and sys.argv[2] == "dark":
            ports = [(port, f"指定ポート {port} (黒地白)", 0, 7)]
        else:
            ports = [(port, f"指定ポート {port} (白地黒)", 7, 0)]
    
    results = []
    for port, name, bg, fg in ports:
        success = test_esp32(port, name, bg, fg)
        results.append((port, name, success))
    
    # 結果サマリ
    print("\n" + "="*50)
    print(" テスト結果")
    print("="*50)
    for port, name, success in results:
        status = "✅ OK" if success else "❌ NG"
        print(f"  {name}: {status}")
    
    all_ok = all(r[2] for r in results)
    if all_ok:
        print("\n🎉 全てのESP32が正常に接続されています!")
    else:
        print("\n⚠️ 接続に問題があるデバイスがあります。")
        print("   - COMポート番号を確認してください")
        print("   - デバイスマネージャーで接続状態を確認してください")


if __name__ == "__main__":
    main()
