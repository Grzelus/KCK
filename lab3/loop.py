from pathlib import Path
from inf163986 import classify_gender


def main():
    pliki_dir = Path(__file__).resolve().parent / "pliki_wav"
    wav_files = sorted(pliki_dir.glob("*.wav"))

    if not wav_files:
        print(f"Nie znaleziono plików .wav w katalogu: {pliki_dir}")
        return

    correct = 0
    total = 0
    errors = []

    for wav_path in wav_files:
        expected = wav_path.stem.split("_")[-1].upper()
        predicted = classify_gender(str(wav_path))
        total += 1

        if predicted == expected:
            correct += 1
        else:
            errors.append((wav_path.name, expected, predicted))

    accuracy = (correct / total) * 100.0
    print(f"Poprawnie sklasyfikowane: {correct}/{total} ({accuracy:.2f}%)")

    if errors:
        print("\nBłędne klasyfikacje:")
        for filename, expected, predicted in errors:
            print(f"  {filename}: oczekiwano {expected}, otrzymano {predicted}")


if __name__ == "__main__":
    main()
