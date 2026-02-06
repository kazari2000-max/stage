"""
main_v2.py - 新会話アーキテクチャ版（Queue方式・安定版）

会話モード:
- AI_DEBATE: AI同士が音声で会話（人間マイクOFF）
- HUMAN_1ON1: 人間と特定AIの1対1会話
- SWITCH_PARTNER: 会話相手切替（履歴要約を共有）

アーキテクチャ:
- receive_loop → Queue → speaker_task（非同期再生）
- ソフト/ハード割り込み対応
"""

import os
import asyncio
import json
import base64
import random
from enum import Enum, auto
from typing import Optional, Dict, Tuple, Any, List

import websockets
import pyaudio
import numpy as np
from dotenv import load_dotenv

from avatar_controller import AvatarController, calculate_lip_sync_volume
import script_loader
from script_loader import ScriptSection
import config

# ============
# Env / Config
# ============
load_dotenv()
API_KEY = os.getenv("OPENAI_API_KEY")
if not API_KEY:
    raise ValueError("OPENAI_API_KEY が見つかりません。.env を確認してください。")

URL = "wss://api.openai.com/v1/realtime?model=gpt-4o-realtime-preview"

CHUNK = 512
FORMAT = pyaudio.paInt16
CHANNELS = 1
RATE = 24000

MIC_THRESHOLD = 360



END_KEYWORDS = ["ありがとうございました", "以上です", "終わります", "おしまい"]


class ConversationMode(Enum):
    IDLE = auto()
    AI_DEBATE = auto()
    HUMAN_1ON1 = auto()
    ALL_STOP = auto()


class ConversationHistory:
    def __init__(self):
        self.entries: List[Dict[str, str]] = []
    
    def add(self, speaker: str, text: str):
        self.entries.append({"speaker": speaker, "text": text})
    
    def get_summary(self, max_entries: int = 5) -> str:
        recent = self.entries[-max_entries:] if len(self.entries) > max_entries else self.entries
        if not recent:
            return "（まだ会話はありません）"
        lines = [f"{e['speaker']}: {e['text']}" for e in recent]
        return "\n".join(lines)
    
    def clear(self):
        self.entries = []


# ==================
# Queue Messages
# ==================
def msg_audio_chunk(gen: int, utt: int, agent: str, pcm: bytes) -> Dict[str, Any]:
    return {"type": "audio", "gen": gen, "utt": utt, "agent": agent, "pcm": pcm}

def msg_end_utt(gen: int, utt: int, agent: str) -> Dict[str, Any]:
    return {"type": "end", "gen": gen, "utt": utt, "agent": agent}

def msg_flush(gen: int) -> Dict[str, Any]:
    return {"type": "flush", "gen": gen}


class StudioController:
    def __init__(self):
        self.agents: List["CommentatorAgent"] = []
        self.agents_by_name: Dict[str, "CommentatorAgent"] = {}

        self.mode: ConversationMode = ConversationMode.IDLE
        self.active_partner: Optional["CommentatorAgent"] = None
        self.current_speaker: Optional["CommentatorAgent"] = None
        self.lock = asyncio.Lock()

        self.audio_queue: Optional[asyncio.Queue] = None
        self.generation_id: int = 1
        self._utt_counter: int = 0
        self._playback_done: Dict[Tuple[int, int, str], asyncio.Event] = {}
        
        self.history = ConversationHistory()
        self.end_1on1_requested = False
        
        self.speaker_stream: Optional[pyaudio.Stream] = None
        self._hard_interrupt_flag = False

    def set_audio_queue(self, q: asyncio.Queue):
        self.audio_queue = q

    def set_speaker_stream(self, stream: pyaudio.Stream):
        self.speaker_stream = stream

    def add_agent(self, agent: "CommentatorAgent"):
        self.agents.append(agent)
        self.agents_by_name[agent.name] = agent

    def set_mode(self, mode: ConversationMode, partner: Optional["CommentatorAgent"] = None):
        self.mode = mode
        self.active_partner = partner
        self.end_1on1_requested = False
        
        if mode == ConversationMode.AI_DEBATE:
            print("\n🎙️ AI討論モード（人間マイクOFF）")
        elif mode == ConversationMode.HUMAN_1ON1:
            print(f"\n🎤 1対1会話モード: {partner.name if partner else 'None'}")
        elif mode == ConversationMode.ALL_STOP:
            print("\n🛑 全停止")

    def new_utterance(self, agent_name: str) -> Tuple[int, int]:
        self._utt_counter += 1
        gen = self.generation_id
        utt = self._utt_counter
        ev = asyncio.Event()
        self._playback_done[(gen, utt, agent_name)] = ev
        return gen, utt

    async def wait_playback_done(self, gen: int, utt: int, agent_name: str, timeout: Optional[float] = None):
        ev = self._playback_done.get((gen, utt, agent_name))
        if ev is None:
            return
        if timeout is None:
            await ev.wait()
        else:
            await asyncio.wait_for(ev.wait(), timeout=timeout)

    def mark_playback_done(self, gen: int, utt: int, agent_name: str):
        ev = self._playback_done.get((gen, utt, agent_name))
        if ev and not ev.is_set():
            ev.set()

        agent = self.agents_by_name.get(agent_name)
        if agent is not None:
            if self.current_speaker == agent:
                self.current_speaker = None
            if agent.avatar:
                agent.avatar.close_mouth()

        self._playback_done.pop((gen, utt, agent_name), None)

    def _mark_all_pending_playback_done(self):
        for k, ev in list(self._playback_done.items()):
            if not ev.is_set():
                ev.set()
        self._playback_done.clear()

    async def hard_interrupt(self):
        """ハード割り込み: 全停止"""
        print("\n⚡ ハード割り込み...")
        
        self._hard_interrupt_flag = True
        self.generation_id += 1
        new_gen = self.generation_id
        
        if self.speaker_stream:
            try:
                self.speaker_stream.stop_stream()
                self.speaker_stream.start_stream()
            except:
                pass
        
        if self.audio_queue is not None:
            while not self.audio_queue.empty():
                try:
                    self.audio_queue.get_nowait()
                    self.audio_queue.task_done()
                except asyncio.QueueEmpty:
                    break
            await self.audio_queue.put(msg_flush(new_gen))

        self._mark_all_pending_playback_done()

        if self.current_speaker is not None:
            if self.current_speaker.avatar:
                self.current_speaker.avatar.close_mouth()

        self.current_speaker = None

        for agent in self.agents:
            await agent.cancel_response()
            if agent.avatar:
                agent.avatar.close_mouth()
        
        self._hard_interrupt_flag = False
        print("   ✓ ハード割り込み完了")

    def is_agent_allowed_to_output(self, agent: "CommentatorAgent") -> bool:
        if self._hard_interrupt_flag:
            return False
        if self.mode == ConversationMode.ALL_STOP:
            return False
        if self.mode == ConversationMode.HUMAN_1ON1:
            return agent == self.active_partner
        if self.mode == ConversationMode.AI_DEBATE:
            return True
        return False

    async def acquire_speaker(self, agent: "CommentatorAgent") -> bool:
        if self._hard_interrupt_flag:
            return False
        if not self.is_agent_allowed_to_output(agent):
            return False
        if self.current_speaker and self.current_speaker != agent:
            return False
        if self.current_speaker is None:
            async with self.lock:
                self.current_speaker = agent
        return True
    
    def check_end_keyword(self, text: str) -> bool:
        for kw in END_KEYWORDS:
            if kw in text:
                return True
        return False


class CommentatorAgent:
    def __init__(self, name: str, voice: str, controller: StudioController, 
                 instructions: str, avatar: Optional[AvatarController] = None):
        self.name = name
        self.voice = voice
        self.controller = controller
        self.instructions = instructions
        self.avatar = avatar
        self.ws = None
        self.last_transcript: str = ""
        self.current_gen: int = 0
        self.current_utt: int = 0
        self._is_speaking = False

    async def connect(self):
        headers = {
            "Authorization": f"Bearer {API_KEY}",
            "OpenAI-Beta": "realtime=v1",
        }
        print(f"[{self.name}] 接続中...")
        self.ws = await websockets.connect(URL, additional_headers=headers)

        session_config = {
            "type": "session.update",
            "session": {
                "modalities": ["text", "audio"],
                "voice": self.voice,
                "instructions": self.instructions,
                "input_audio_transcription": {"model": "whisper-1"},
                "turn_detection": {"type": "server_vad"},
            },
        }
        await self.ws.send(json.dumps(session_config))
        print(f"[{self.name}] 接続完了")

        if self.avatar:
            self.avatar.draw_face_base()

    async def send_audio(self, audio_b64: str):
        if not self.ws:
            return
        await self.ws.send(json.dumps({
            "type": "input_audio_buffer.append",
            "audio": audio_b64
        }))

    async def send_text_and_respond(self, text: str) -> Tuple[int, int]:
        if not self.ws:
            return 0, 0

        gen, utt = self.controller.new_utterance(self.name)
        self.current_gen = gen
        self.current_utt = utt

        await self.ws.send(json.dumps({"type": "input_audio_buffer.clear"}))
        await self.ws.send(
            json.dumps({
                "type": "conversation.item.create",
                "item": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                },
            })
        )
        await self.ws.send(json.dumps({"type": "response.create"}))
        return gen, utt

    async def cancel_response(self):
        if not self.ws:
            return
        await self.ws.send(json.dumps({"type": "input_audio_buffer.clear"}))
        await self.ws.send(json.dumps({"type": "response.cancel"}))

    async def receive_loop(self, audio_queue: asyncio.Queue):
        """受信ループ（Queue方式）"""
        try:
            async for message in self.ws:
                if self.controller._hard_interrupt_flag:
                    continue
                    
                data = json.loads(message)
                event_type = data.get("type")

                if event_type == "input_audio_buffer.speech_started":
                    print(f"\n🎤 [{self.name}] ユーザー発話開始検知")
                    self._is_speaking = False
                    continue

                elif event_type == "input_audio_buffer.speech_stopped":
                    print(f"\n🎤 [{self.name}] ユーザー発話終了 → 応答待ち")
                    continue

                elif event_type == "response.audio.delta":
                    b64_data = data["delta"]

                    if self.current_gen != self.controller.generation_id:
                        continue

                    if not self.controller.is_agent_allowed_to_output(self):
                        await self.cancel_response()
                        continue

                    ok = await self.controller.acquire_speaker(self)
                    if not ok:
                        await self.cancel_response()
                        continue

                    self._is_speaking = True
                    gen = self.current_gen
                    utt = self.current_utt
                    pcm = base64.b64decode(b64_data)
                    await audio_queue.put(msg_audio_chunk(gen, utt, self.name, pcm))

                elif event_type == "response.done":
                    self._is_speaking = False
                    if self.current_gen != self.controller.generation_id:
                        continue
                    gen = self.current_gen
                    utt = self.current_utt
                    await audio_queue.put(msg_end_utt(gen, utt, self.name))

                elif event_type == "response.audio_transcript.done":
                    tr = data.get("transcript") or ""
                    self.last_transcript = tr.strip()
                    if self.last_transcript:
                        print(f"\n📺 {self.name}:\n{self.last_transcript}")
                        self.controller.history.add(self.name, self.last_transcript)
                        if self.controller.mode == ConversationMode.HUMAN_1ON1:
                            if self.controller.check_end_keyword(self.last_transcript):
                                print("\n🔔 終了キーワード検知")
                                self.controller.end_1on1_requested = True

        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[{self.name}] Error: {e}")

    async def close(self):
        if self.ws:
            await self.ws.close()
        if self.avatar:
            self.avatar.close()


async def microphone_task(controller: StudioController, agents: List[CommentatorAgent], p: pyaudio.PyAudio):
    stream = p.open(
        format=FORMAT,
        channels=CHANNELS,
        rate=RATE,
        input=True,
        frames_per_buffer=CHUNK,
    )
    print("\n🎤 マイク準備完了")

    try:
        while True:
            data = await asyncio.to_thread(stream.read, CHUNK, exception_on_overflow=False)
            
            if controller.mode == ConversationMode.HUMAN_1ON1 and controller.active_partner:
                audio_b64 = base64.b64encode(data).decode("utf-8")
                await controller.active_partner.send_audio(audio_b64)
            
            await asyncio.sleep(0.001)
    finally:
        stream.stop_stream()
        stream.close()


async def speaker_task(audio_queue: asyncio.Queue, controller: StudioController, p: pyaudio.PyAudio):
    stream = p.open(format=FORMAT, channels=CHANNELS, rate=RATE, output=True)
    controller.set_speaker_stream(stream)
    
    active_gen = controller.generation_id

    try:
        while True:
            try:
                item = await asyncio.wait_for(audio_queue.get(), timeout=0.1)
            except asyncio.TimeoutError:
                continue
                
            if item is None:
                audio_queue.task_done()
                break

            t = item.get("type")

            if t == "flush":
                active_gen = item["gen"]
                while not audio_queue.empty():
                    try:
                        audio_queue.get_nowait()
                        audio_queue.task_done()
                    except asyncio.QueueEmpty:
                        break
                audio_queue.task_done()
                continue

            gen = item.get("gen", 0)
            if gen != active_gen:
                audio_queue.task_done()
                continue

            if t == "audio":
                if controller._hard_interrupt_flag:
                    audio_queue.task_done()
                    continue
                    
                pcm = item["pcm"]
                agent_name = item.get("agent")

                agent = controller.agents_by_name.get(agent_name)
                # リップシンク用のボリューム計算（リサンプリング後のデータを使用）
                if agent and agent.avatar:
                    # PCMが変更されている可能性があるため再読み込み
                    audio_np_for_lip = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
                    rms = np.sqrt(np.mean(audio_np_for_lip**2))
                    volume = calculate_lip_sync_volume(rms)
                    agent.avatar.update_mouth(volume)

                try:
                    await asyncio.to_thread(stream.write, pcm)
                except OSError:
                    pass
                audio_queue.task_done()
                continue

            if t == "end":
                controller.mark_playback_done(item["gen"], item["utt"], item["agent"])
                audio_queue.task_done()
                continue

            audio_queue.task_done()

    finally:
        stream.stop_stream()
        stream.close()


async def blink_task(avatar: AvatarController):
    if avatar is None:
        return
    
    while True:
        wait_time = random.uniform(2.0, 6.0)
        await asyncio.sleep(wait_time)
        
        avatar.draw_eyes(is_open=False)
        await asyncio.sleep(0.15)
        avatar.draw_eyes(is_open=True)
        
        if random.random() < 0.2:
            await asyncio.sleep(0.1)
            avatar.draw_eyes(is_open=False)
            await asyncio.sleep(0.15)
            avatar.draw_eyes(is_open=True)


class ShowController:
    def __init__(self, controller: StudioController, agent_a: CommentatorAgent, agent_b: CommentatorAgent, agent_c: CommentatorAgent):
        self.controller = controller
        self.a = agent_a
        self.b = agent_b
        self.c = agent_c
        self.agents = [agent_a, agent_b, agent_c]

    async def start_ai_debate(self, topic: str):
        self.controller.set_mode(ConversationMode.AI_DEBATE)
        prompt = f"テーマ「{topic}」について討論してください。"
        await self.a.send_text_and_respond(prompt)
        print("\n🎙️ AI討論開始！")

    async def stop_ai_debate(self):
        await self.controller.hard_interrupt()
        self.controller.set_mode(ConversationMode.IDLE)

    async def start_1on1(self, partner: CommentatorAgent):
        self.controller.set_mode(ConversationMode.HUMAN_1ON1, partner=partner)
        summary = self.controller.history.get_summary()
        prompt = f"視聴者と1対1で会話します。\n【履歴】\n{summary}"
        await partner.send_text_and_respond(prompt)
        print(f"\n🎤 {partner.name}との1対1会話開始！")

    async def end_1on1(self):
        await self.controller.hard_interrupt()
        self.controller.set_mode(ConversationMode.IDLE)

    async def switch_partner(self, from_agent: CommentatorAgent, to_agent: CommentatorAgent):
        await self.controller.hard_interrupt()
        print(f"\n🔄 会話相手切替: {from_agent.name} → {to_agent.name}")
        await self.start_1on1(to_agent)

    async def stop_all(self):
        await self.controller.hard_interrupt()
        self.controller.set_mode(ConversationMode.ALL_STOP)

    # ==========================
    # 台本エンジン実装
    # ==========================
    async def run_script(self, path: str):
        try:
            print(f"\n📂 台本読み込み中: {path}")
            script_data = await asyncio.to_thread(script_loader.load_script, path)
        except FileNotFoundError:
            print(f"❌ ファイルが見つかりません: {path}")
            return
        except Exception as e:
            print(f"❌ 台本エラー: {e}")
            return

        print(f"\n🎬 台本開始: {script_data.title}")
        print(f"   登場: {script_data.agents}")
        
        # モードをIDLEにしておく（1on1等はセクション内で切り替え）
        self.controller.set_mode(ConversationMode.IDLE)
        
        try:
            for section in script_data.sections:
                if self.controller._hard_interrupt_flag:
                    print("⚡ 台本中断")
                    break
                    
                print(f"\n--- Section {section.id}: {section.title} [{section.type}] ---")
                await self._execute_section(section)
                
        except asyncio.CancelledError:
            print("🚫 台本キャンセル")
        except Exception as e:
            print(f"❌ 実行エラー: {e}")
            import traceback
            traceback.print_exc()
        finally:
            print("\n🏁 台本終了")
            await self.controller.hard_interrupt()

    async def _execute_section(self, section: ScriptSection):
        if section.type == "pause":
            await self._process_pause(section)
        elif section.type == "sequence":
            await self._process_sequence(section)
        elif section.type == "1on1":
            await self._process_1on1(section)
        elif section.type == "free_debate":
            await self._process_free_debate(section)
        elif section.type == "debate":
            # 簡易実装: sequenceと同様に扱う（将来的にラウンド制御などを追加可能）
            # 今回のdemo_full.yamlではsequenceを使っているためここには来ない想定
            pass
        else:
            print(f"⚠️ 未対応のセクションタイプ: {section.type}")

    async def _process_pause(self, section: ScriptSection):
        if section.message:
            print(f"\n💬 {section.message}")
        print("👉 [Enter]キーで次へ進みます...")
        await self._wait_for_enter()

    async def _process_sequence(self, section: ScriptSection):
        # AI討論モードとみなして実行
        self.controller.set_mode(ConversationMode.AI_DEBATE)
        
        for step in section.steps:
            if self.controller._hard_interrupt_flag:
                break
                
            agent_name = step.agent
            agent = self.controller.agents_by_name.get(f"コメンテーター{agent_name.upper()}")
            if not agent:
                print(f"⚠️ エージェントが見つかりません: {step.agent}")
                continue
            
            print(f"\n🗣️ {agent.name} の発話指示...")
            gen, utt = await agent.send_text_and_respond(step.text)
            
            # 発話完了まで待機
            await self.controller.wait_playback_done(gen, utt, agent.name)
            # 少し間を開ける
            await asyncio.sleep(0.5)

    async def _process_free_debate(self, section: ScriptSection):
        self.controller.set_mode(ConversationMode.AI_DEBATE)
        
        topic = section.topic
        rounds = section.rounds
        order = section.order if section.order else ["a", "b", "c"]
        
        print(f"\n🎙️ 自由討論開始: テーマ「{topic}」 ({rounds}ターン)")
        
        last_transcript = ""
        last_agent_name = ""

        # ラウンド数分ループ
        for i in range(rounds):
            if self.controller._hard_interrupt_flag:
                break
            
            # 現在の話者決定 (ラウンドロビン)
            current_role_id = order[i % len(order)]
            agent = self.controller.agents_by_name.get(f"コメンテーター{current_role_id.upper()}")
            
            if not agent:
                print(f"⚠️ エージェントが見つかりません: {current_role_id}")
                continue

            # プロンプト作成
            if i == 0:
                # 初回: 話題提起
                prompt = f"テーマ「{topic}」について、あなたの立場から議論を開始してください。"
            else:
                # 2回目以降: 前の発言を踏まえる
                prompt = f"{last_agent_name}が「{last_transcript}」と言いました。これに対して、あなたの立場から反論や意見を述べて議論を進めてください。"

            print(f"\n🗣️ {agent.name} への指示 (Turn {i+1}/{rounds})...")
            gen, utt = await agent.send_text_and_respond(prompt)
            
            # 発話完了まで待機
            await self.controller.wait_playback_done(gen, utt, agent.name)
            
            # 発言内容を保存（次の人のため）
            if agent.last_transcript:
                last_transcript = agent.last_transcript
                last_agent_name = agent.name
            
            await asyncio.sleep(0.5)

    async def _process_1on1(self, section: ScriptSection):
        agent_name = section.agent
        agent = self.controller.agents_by_name.get(f"コメンテーター{agent_name.upper()}")
        if not agent:
            print(f"⚠️ エージェントが見つかりません: {section.agent}")
            return

        self.controller.set_mode(ConversationMode.HUMAN_1ON1, partner=agent)
        
        # 導入プロンプトがあれば発話
        if section.intro_prompt:
            print(f"\n🗣️ {agent.name} への導入指示...")
            gen, utt = await agent.send_text_and_respond(section.intro_prompt)
            await self.controller.wait_playback_done(gen, utt, agent.name)

        print(f"\n🎤 {agent.name} との1対1会話開始 (Script)")
        print("👉 会話を終了するには [Enter] を押してください（または 'end' コマンド相当）")
        
        # Enterキー待機中も会話は main_v2.py のバックグラウンドタスクで動く
        # ここでは単にEnterを待つだけで、その間マイク-スピーカーは繋がっている
        await self._wait_for_enter()
        
        await self.end_1on1()

    async def _wait_for_enter(self):
        await asyncio.to_thread(input, "")


HELP_TEXT = """
=== 新会話アーキテクチャ v2 ===
script <file>  : 台本実行 (例: script demo_full.yaml)
debate <topic> : AI討論開始 (旧モード)
stop           : 停止
1a / 1b / 1c   : 1対1会話
end            : 1対1終了
switch         : 相手切替
history / clear / help / exit
""".strip()


async def cli_loop(show: ShowController, controller: StudioController):
    print(HELP_TEXT)
    
    while True:
        try:
            cmd = await asyncio.to_thread(input, "cmd> ")
            cmd = (cmd or "").strip().lower()
            
            if cmd == "":
                continue
            elif cmd.startswith("script"):
                parts = cmd.split(" ", 1)
                path = parts[1] if len(parts) > 1 else "demo_full.yaml"
                await show.run_script(path)
            elif cmd.startswith("debate"):
                parts = cmd.split(" ", 1)
                topic = parts[1] if len(parts) > 1 else "AIと社会の未来"
                await show.start_ai_debate(topic)
            elif cmd == "stop":
                await show.stop_all()
            elif cmd == "1a":
                await show.start_1on1(show.a)
            elif cmd == "1b":
                await show.start_1on1(show.b)
            elif cmd == "1c":
                await show.start_1on1(show.c)
            elif cmd == "end":
                await show.end_1on1()
            elif cmd == "switch":
                # A → B → C → A のローテーション
                if controller.active_partner == show.a:
                    await show.switch_partner(show.a, show.b)
                elif controller.active_partner == show.b:
                    await show.switch_partner(show.b, show.c)
                elif controller.active_partner == show.c:
                    await show.switch_partner(show.c, show.a)
            elif cmd == "history":
                print(controller.history.get_summary(max_entries=10))
            elif cmd == "clear":
                controller.history.clear()
            elif cmd in ("help", "h", "?"):
                print(HELP_TEXT)
            elif cmd in ("exit", "quit", "q"):
                break
        except asyncio.CancelledError:
            break
        except Exception as e:
            print(f"⚠️ エラー: {e}")


async def main():
    p = pyaudio.PyAudio()
    audio_queue: asyncio.Queue = asyncio.Queue()

    controller = StudioController()
    controller.set_audio_queue(audio_queue)

    # Configから設定を読み込み
    cfg_a = config.AGENTS["a"]
    cfg_b = config.AGENTS["b"]
    cfg_c = config.AGENTS["c"]

    avatar_a = AvatarController(cfg_a["port"], bg_color=cfg_a["color"]["bg"], fg_color=cfg_a["color"]["fg"])
    avatar_b = AvatarController(cfg_b["port"], bg_color=cfg_b["color"]["bg"], fg_color=cfg_b["color"]["fg"])
    avatar_c = AvatarController(cfg_c["port"], bg_color=cfg_c["color"]["bg"], fg_color=cfg_c["color"]["fg"])

    agent_a = CommentatorAgent(
        name=cfg_a["name"],
        voice=cfg_a["voice"],
        controller=controller,
        instructions=config.BASE_INSTRUCTION + "\n" + cfg_a["personality"],
        avatar=avatar_a,
    )
    agent_b = CommentatorAgent(
        name=cfg_b["name"],
        voice=cfg_b["voice"],
        controller=controller,
        instructions=config.BASE_INSTRUCTION + "\n" + cfg_b["personality"],
        avatar=avatar_b,
    )
    agent_c = CommentatorAgent(
        name=cfg_c["name"],
        voice=cfg_c["voice"],
        controller=controller,
        instructions=config.BASE_INSTRUCTION + "\n" + cfg_c["personality"],
        avatar=avatar_c,
    )

    controller.add_agent(agent_a)
    controller.add_agent(agent_b)
    controller.add_agent(agent_c)

    show = ShowController(controller, agent_a, agent_b, agent_c)

    try:
        await asyncio.gather(agent_a.connect(), agent_b.connect(), agent_c.connect())

        tasks = [
            asyncio.create_task(agent_a.receive_loop(audio_queue), name="agent_a"),
            asyncio.create_task(agent_b.receive_loop(audio_queue), name="agent_b"),
            asyncio.create_task(agent_c.receive_loop(audio_queue), name="agent_c"),
            asyncio.create_task(microphone_task(controller, [agent_a, agent_b, agent_c], p), name="mic"),
            asyncio.create_task(speaker_task(audio_queue, controller, p), name="speaker"),
            asyncio.create_task(cli_loop(show, controller), name="cli"),
            asyncio.create_task(blink_task(avatar_a), name="blink_a"),
            asyncio.create_task(blink_task(avatar_b), name="blink_b"),
            asyncio.create_task(blink_task(avatar_c), name="blink_c"),
        ]

        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

        print("\n📋 タスク終了検知:")
        for task in done:
            if task.exception():
                print(f"  ❌ [{task.get_name()}] {task.exception()}")
            else:
                print(f"  ✅ [{task.get_name()}] 正常終了")

        await controller.hard_interrupt()
        await audio_queue.put(None)

        for t in pending:
            t.cancel()

    finally:
        try:
            await agent_a.close()
            await agent_b.close()
            await agent_c.close()
        except:
            pass
        p.terminate()


if __name__ == "__main__":
    asyncio.run(main())
