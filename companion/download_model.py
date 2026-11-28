from huggingface_hub import snapshot_download

from companion.asr import MODEL_DIR


def main() -> None:
    snapshot_download(
        "dropbox-dash/faster-whisper-large-v3-turbo",
        local_dir=str(MODEL_DIR),
        allow_patterns=["*.json", "*.bin", "*.txt"],
    )
    print(f"Whisper model downloaded to {MODEL_DIR}")


if __name__ == "__main__":
    main()
