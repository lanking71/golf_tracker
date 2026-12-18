"""
음성 파일 만들기 도구 (44단계): ElevenLabs로 'Ready' 안내 음성을 만들어 assets/voice/ready.wav로 저장한다.

왜 미리 만들어 두나:
- 프로그램이 공이 준비될 때마다 인터넷으로 음성을 받으면 느리고, 현장 PC가 인터넷에 안 붙어 있으면 소리가 안 난다.
- API 키를 exe 안에 넣으면 키가 새어 나갈 수 있다.
그래서 한 번만 만들어 파일로 저장하고, 프로그램(src/voice.py)은 그 파일만 재생한다.

사용법 (프로젝트 폴더에서):
    venv\\Scripts\\python.exe tools\\make_voice.py              (기본: "Ready", Sarah 목소리)
    venv\\Scripts\\python.exe tools\\make_voice.py "Ready." 다른목소리ID

API 키는 프로젝트 폴더의 .env 파일에 ELEVENLABS_API_KEY=... 로 적어 둔다 (.env는 git에 올리지 않는다).
"""

import json
import sys
import urllib.error
import urllib.request
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "assets" / "voice" / "ready.wav"

# Sarah: 여성, 미국 억양, TV 아나운서용(entertainment_tv), 차분하고 자신감 있는 목소리 (ElevenLabs 기본 목소리)
DEFAULT_VOICE_ID = "EXAVITQu4vr4xnSDxMaL"
DEFAULT_TEXT = "Ready."
MODEL_ID = "eleven_multilingual_v2"
# pcm_24000 = 압축 없는 16비트 소리 데이터(24000Hz, 모노 - 안내 음성에 충분. 44100Hz는 Pro 요금제만 됨). 앞에 WAV 머리말만 붙이면 바로 재생된다
OUTPUT_FORMAT = "pcm_24000"
SAMPLE_RATE = 24000


def read_api_key() -> str:
    """.env 파일에서 ELEVENLABS_API_KEY 값을 읽는다 (화면에 출력하지 않는다)."""
    env_path = ROOT / ".env"
    if not env_path.exists():
        sys.exit(f"{env_path} 파일이 없습니다. ELEVENLABS_API_KEY=키 를 적어 주세요.")
    for line in env_path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("ELEVENLABS_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit(".env 파일에 ELEVENLABS_API_KEY 가 없습니다.")


def make_voice(text: str, voice_id: str) -> Path:
    """ElevenLabs에 문구를 보내 음성을 받아 WAV 파일로 저장하고, 저장한 경로를 돌려준다."""
    body = json.dumps(
        {
            "text": text,
            "model_id": MODEL_ID,
            # stability가 높을수록 또박또박 일정하게 읽는다 (안내 방송 느낌)
            "voice_settings": {"stability": 0.6, "similarity_boost": 0.8, "style": 0.2, "use_speaker_boost": True},
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}?output_format={OUTPUT_FORMAT}",
        data=body,
        headers={"xi-api-key": read_api_key(), "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            pcm = response.read()
    except urllib.error.HTTPError as error:
        # 키가 틀렸거나, 요금제에서 쓸 수 없는 형식·목소리일 때 ElevenLabs가 이유를 알려 준다
        sys.exit(f"ElevenLabs 오류 {error.code}: {error.read().decode('utf-8', 'replace')}")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(OUTPUT), "wb") as wav:
        wav.setnchannels(1)  # 모노
        wav.setsampwidth(2)  # 16비트
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return OUTPUT


if __name__ == "__main__":
    text = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_TEXT
    voice_id = sys.argv[2] if len(sys.argv) > 2 else DEFAULT_VOICE_ID
    path = make_voice(text, voice_id)
    seconds = path.stat().st_size / (SAMPLE_RATE * 2)
    print(f"저장했습니다: {path} (약 {seconds:.1f}초)")
