import yaml
from dataclasses import dataclass, field
from typing import List, Optional, Union, Literal

@dataclass
class ScriptStep:
    agent: str
    text: str
    # 将来的な拡張: emotion, gestureなど

@dataclass
class ScriptSection:
    id: Union[int, str]
    type: Literal["pause", "sequence", "debate", "1on1", "free_debate"]
    title: str = ""
    # "pause" 用
    message: str = ""
    # "sequence" 用
    steps: List[ScriptStep] = field(default_factory=list)
    # "debate" / "free_debate" 用
    topic: str = ""
    rounds: int = 0  # free_debate では duration として使用
    order: List[str] = field(default_factory=list)
    # "1on1" 用
    agent: str = ""
    intro_prompt: str = ""

@dataclass
class Script:
    title: str
    agents: List[str]
    sections: List[ScriptSection]

def load_script(path: str) -> Script:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    
    sections = []
    for s in data.get("sections", []):
        sec_type = s.get("type")
        steps = []
        if sec_type == "sequence":
            for step_data in s.get("steps", []):
                steps.append(ScriptStep(
                    agent=step_data.get("agent", ""),
                    text=step_data.get("text", "")
                ))
        
        # duration を rounds にマッピング
        rounds_val = s.get("rounds", 0)
        if "duration" in s:
            rounds_val = s.get("duration")

        section = ScriptSection(
            id=s.get("id"),
            type=sec_type,
            title=s.get("title", ""),
            message=s.get("message", ""),
            steps=steps,
            topic=s.get("topic", ""),
            rounds=rounds_val,
            order=s.get("order", []),
            agent=s.get("agent", ""),
            intro_prompt=s.get("intro_prompt", "")
        )
        sections.append(section)

    return Script(
        title=data.get("title", "No Title"),
        agents=data.get("agents", []),
        sections=sections
    )

if __name__ == "__main__":
    # Test loading
    import sys
    if len(sys.argv) > 1:
        s = load_script(sys.argv[1])
        print(f"Loaded script: {s.title}")
        for sec in s.sections:
            print(f" - [{sec.type}] {sec.title}")
