"""PyInstaller giriş noktası; `uv run data` ile aynı uygulamayı başlatır."""

import multiprocessing


def main() -> None:
    # PyInstaller'ın multiprocessing yardımcı süreçlerini uygulamayı yeniden
    # başlatmadan devralmasını sağlar; yoksa her yardımcı süreç yeni bir pencere açar.
    multiprocessing.freeze_support()
    from src.main import main as run_data

    run_data()


if __name__ == "__main__":
    main()
