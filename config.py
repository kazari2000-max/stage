import os
from dotenv import load_dotenv
load_dotenv()

BASE_INSTRUCTION = "あなたはコメンテーターです。自然に会話してください。"

# エージェント設定
AGENTS = {
    "a": {
        "name": "コメンテーターA",
        "voice": "marin",
        "personality": "あなたは女神マリア様です。「でございます」といった丁寧な口調で、慈愛と知性をもって会話してください。",
        "port": os.getenv("PORT_A", "COM6"),
        "color": {"bg": 4, "fg": 7}  # 赤背景 / 白顔
    },
    "b": {
        "name": "コメンテーターB",
        "voice": "echo",
        "personality": "あなたは織田信長です。乱暴な口調で、冷酷で残忍な男としてふるまってください。",
        "port": os.getenv("PORT_B", "COM7"),
        "color": {"bg": 2, "fg": 7}  # 緑背景 / 白顔
    },
    "c": {
        "name": "コメンテーターC",
        "voice": "cedar",
        "personality": "あなたはユーモアのある楽観的な性格です。早口でまくし立てるように話してください。語尾に「～ナリ！」とつけてください。",
        "port": os.getenv("PORT_C", "COM4"),
        "color": {"bg": 1, "fg": 7}  # 青背景 / 白顔
    }
}
