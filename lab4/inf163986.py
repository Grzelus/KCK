import sys
import warnings
from math import gcd
import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly
from scipy.linalg import solve_toeplitz

warnings.filterwarnings("ignore")

#=======================================================================

# Wymagane: numpy, scipy
# Uruchomienie: python inf163986.py plik.wav

#=======================================================================

# Progi przedziałów częstotliwości podstawowej f0 (Hz)
MALE_MAX_HZ = 165.0
FEMALE_MIN_HZ = 180.0
# Próg średniej częstotliwości formantów F1-F3 (Hz) dla strefy niepewnej
FORMANT_THRESHOLD_HZ = 1550.0
# Maksymalna liczba przejść przez zero na sekundę dla ramki dźwięcznej
ZCR_MAX_PER_SEC = 8820.0



def load_mono_audio(filepath: str):
    sr, data = wavfile.read(filepath)
    #wyciąganie średniej z wielu kanałów, tworzenie dźwięku mono
    if data.ndim > 1:
        data = data.mean(axis=1)
    data = data.astype(np.float64)
    #obniżenie wykresu o średnią / szum
    data -= np.mean(data)
    peak = np.max(np.abs(data))
    #normalizacja wykresu dzwięku
    if peak > 0:
        data /= peak
    return sr, data


def extract_voiced_frames(data: np.ndarray, sr: int, frame_sec: float = 0.08):
    frame_len = max(256, int(frame_sec * sr))
    hop_len = frame_len // 2
    #jeśli pobrany plik jest krótszy niż ramka, wypełniamy ją zerami
    if len(data) < frame_len:
        padded = np.zeros(frame_len, dtype=np.float64)
        padded[:len(data)] = data
        return [padded], frame_len

    frames = []
    energies = []

    #przechodzimy przez wszystkie ramki, ramki się na siebie nakładają
    for start in range(0, len(data) - frame_len + 1, hop_len):
        frame = data[start:start + frame_len]
        #sprawdzanie średniej amplitudy w danej ramce
        rms = np.sqrt(np.mean(frame ** 2))
        frames.append(frame)
        energies.append(rms)

    max_rms = max(energies) if energies else 0.0
    voiced = []
    for frame, rms in zip(frames, energies):
        #odrzucenie cichych ramek
        if rms < 0.2 * max_rms:
            continue
        # Odrzucenie bezdźwięcznych spółgłosek szumowych (wysoki ZCR)
        zcr = np.mean(np.abs(np.diff(np.sign(frame)))) / 2.0
        #wartość należy zmienić by polepszyć rozwiązanie #EDIT
        if zcr < 0.20:
            voiced.append(frame)

    if not voiced:
        voiced = [frames[int(np.argmax(energies))]]
    return voiced, frame_len


def estimate_f0_hps_and_cepstrum(voiced_frames, frame_len: int, sr: int):
    #stworzenie  okna, wyrównanie ramki na brzegach -> niwelowanie "skoku" przy zapętlaniu
    n_fft = 1 << int(np.ceil(np.log2(max(frame_len * 4, 8192))))
    window = np.hanning(frame_len)
    #tworzenie częstotliwoścni oddalonych o sr/n_fft
    freqs = np.fft.rfftfreq(n_fft, d=1.0 / sr)

    min_f, max_f = 75.0, 280.0
    #EDIT
    num_harmonics = 5
    #zmiana dziedziny w ilość próbek
    q_min = max(1, int(sr / max_f))
    q_max = min(n_fft // 2 - 1, int(sr / min_f))
    lifter_cutoff = max(4, int(0.0025 * sr))

    f0_hps_list = []
    f0_cep_list = []

    for frame in voiced_frames:
        #FFT
        spec = np.abs(np.fft.rfft(frame * window, n=n_fft))
        #logarytmowanie
        log_spec = np.log(spec + 1e-10)

        #stworzenie cepstrum
        cepstrum = np.fft.irfft(log_spec, n=n_fft)
        cep_region = cepstrum[q_min:q_max + 1]
        if len(cep_region) > 0:
            #wyodrębnienie największej wartości w cepstrum
            best_q = q_min + int(np.argmax(cep_region))
            f0_cep_list.append(sr / best_q)

        #Estymacja obwiedni traktu głosowego M(f) i wybielenie widma do E(f)
        liftered = np.zeros_like(cepstrum)
        liftered[:lifter_cutoff] = cepstrum[:lifter_cutoff]
        liftered[-lifter_cutoff + 1:] = cepstrum[-lifter_cutoff + 1:]
        envelope_mag = np.exp(np.real(np.fft.rfft(liftered, n=n_fft)))
        #pozostawienie samego E(f)
        whitened_spec = spec / (envelope_mag + 1e-10)

        # 4. Harmonic Product Spectrum (HPS)
        max_len = len(whitened_spec[::num_harmonics])
        hps = whitened_spec[:max_len].copy()
        for h in range(2, num_harmonics + 1):
            #f0 trafia w kazda kolejna wartosc -> harmonijnosc
            hps *= whitened_spec[::h][:max_len]

        hps_freqs = freqs[:max_len]
        mask = (hps_freqs >= min_f) & (hps_freqs <= max_f)
        if np.any(mask):
            f0_hps_list.append(hps_freqs[mask][int(np.argmax(hps[mask]))])

    f0_hps = float(np.median(f0_hps_list)) if f0_hps_list else 172.5
    f0_cep = float(np.median(f0_cep_list)) if f0_cep_list else f0_hps
    return f0_hps, f0_cep


def estimate_formant_mean_lpc(voiced_frames, sr: int):
    target_sr = 10000
    g = gcd(int(sr), target_sr)
    up, down = target_sr // g, int(sr) // g

    formant_means = []
    # Analiza maksymalnie 40 reprezentatywnych ramek dla szybkości
    step = max(1, len(voiced_frames) // 40)
    for frame in voiced_frames[::step]:
        frame_rs = resample_poly(frame, up, down) if sr != target_sr else frame
        if len(frame_rs) < 32:
            continue

        # Preemfaza (wyrównanie spadku widma tonu krtaniowego -6 dB/okt)
        pre = np.append(frame_rs[0], frame_rs[1:] - 0.97 * frame_rs[:-1])
        w = pre * np.hamming(len(pre))

        order = 12  # Standard: 2 + fs(kHz) = 12 dla 10 kHz
        autocorr = np.correlate(w, w, mode="full")[len(w) - 1:]
        r = autocorr[:order + 1]
        if r[0] <= 1e-12:
            continue

        try:
            a = solve_toeplitz(r[:-1], -r[1:])
        except np.linalg.LinAlgError:
            continue

        roots = np.roots(np.concatenate(([1.0], a)))
        roots = roots[np.imag(roots) > 0]
        if len(roots) == 0:
            continue

        freqs = np.arctan2(np.imag(roots), np.real(roots)) * (target_sr / (2.0 * np.pi))
        bws = -(target_sr / np.pi) * np.log(np.maximum(np.abs(roots), 1e-12))

        valid = sorted([f for f, bw in zip(freqs, bws) if 200.0 <= f <= 4000.0 and bw < 400.0])
        if len(valid) >= 3:
            formant_means.append(np.mean(valid[:3]))

    return float(np.median(formant_means)) if formant_means else None


def classify_gender(filepath: str) -> str:
    sr, data = load_mono_audio(filepath)
    voiced_frames, frame_len = extract_voiced_frames(data, sr)
    f0_hps, f0_cep = estimate_f0_hps_and_cepstrum(voiced_frames, frame_len, sr)

    # 1. Przedziały jednoznaczne
    if f0_hps < MALE_MAX_HZ:
        return "M"
    if f0_hps > FEMALE_MIN_HZ:
        return "K"

    # 2. Przedział niepewny (165-180 Hz) — Etap A: weryfikacja cepstralna
    if f0_cep < MALE_MAX_HZ - 5.0:
        return "M"
    if f0_cep > FEMALE_MIN_HZ + 5.0:
        return "K"

    # 3. Przedział niepewny — Etap B: analiza formantów traktu głosowego (LPC)
    mean_formant = estimate_formant_mean_lpc(voiced_frames, sr)
    if mean_formant is not None:
        return "K" if mean_formant >= FORMANT_THRESHOLD_HZ else "M"

    # Fallback: punkt środkowy pasma nakładania
    return "K" if ((f0_hps + f0_cep) / 2.0) >= 172.5 else "M"


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(1)
    print(classify_gender(sys.argv[1]))