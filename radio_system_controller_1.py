import sys
import os
import json
import time
import csv
import subprocess
from datetime import datetime
import gc
import threading
from time import sleep
from gpiozero import DigitalOutputDevice, Button
from RPLCD.i2c import CharLCD
from rtlsdr import RtlSdr

# =========================================================
# PATH & IMPORTS KUSTOM
# =========================================================
sys.path.insert(0, "/home/kelompok21/Downloads/cd/rds_rx")
from rds_rx import rds_rx

sys.path.insert(0, "/home/kelompok21/Downloads/cd/fm_scanner")
try:
    from band_scanner import FMBandScanner
except ImportError as e:
    print(f"[!] Peringatan: Gagal memuat band_scanner.py. Alasan: {e}")

# =========================================================
# VARIABEL GLOBAL RDS & LOG INTERCEPTOR (C++ to Python)
# =========================================================
rds_rt = ""
rds_ps = ""
CSV_FILE = "/home/kelompok21/Downloads/cd/rds_log.csv"
CSV_HEADER = ["Waktu", "Freq_MHz", "dBFS", "PS", "RDS_RT", "RDS_RT_ASCII_HEX"]

# Variabel global untuk memori anti-duplikasi berurutan
last_csv_ps = ""
last_csv_rt = ""

def to_ascii_hex(text):
    """Ubah teks menjadi representasi hex per karakter untuk kebutuhan log/debug."""
    if not text:
        return ""

    return " ".join(f"{ord(ch):02X}" for ch in text)

# Inisialisasi file CSV atau baca baris terakhir jika sudah ada
if not os.path.exists(CSV_FILE):
    with open(CSV_FILE, mode='w', newline='', encoding='utf-8') as file:
        writer = csv.writer(file)
        writer.writerow(CSV_HEADER)
else:
    # Mengingat baris terakhir di CSV agar tidak duplikat saat program direstart
    try:
        with open(CSV_FILE, mode='r', encoding='utf-8', newline='') as file:
            reader = list(csv.reader(file))

        if reader:
            header = reader[0]
            if header == CSV_HEADER:
                pass
            elif header == ["Waktu", "PS", "RDS_RT", "RDS_RT_ASCII_HEX"]:
                reader[0] = CSV_HEADER
                for i in range(1, len(reader)):
                    row = reader[i]
                    if len(row) >= 4:
                        reader[i] = [row[0], "", "", row[1], row[2], row[3]]
                with open(CSV_FILE, mode='w', newline='', encoding='utf-8') as file:
                    writer = csv.writer(file)
                    writer.writerows(reader)
            elif header == ["Waktu", "PS", "RDS_RT"]:
                reader[0] = CSV_HEADER
                for i in range(1, len(reader)):
                    row = reader[i]
                    if len(row) >= 3:
                        reader[i] = [row[0], "", "", row[1], row[2], ""]
                with open(CSV_FILE, mode='w', newline='', encoding='utf-8') as file:
                    writer = csv.writer(file)
                    writer.writerows(reader)
            elif header == ["Waktu", "PS", "RDS_RT", "RDS_RT_ASCII"]:
                reader[0] = CSV_HEADER
                for i in range(1, len(reader)):
                    row = reader[i]
                    if len(row) >= 4:
                        reader[i] = [row[0], "", "", row[1], row[2], row[3]]
                with open(CSV_FILE, mode='w', newline='', encoding='utf-8') as file:
                    writer = csv.writer(file)
                    writer.writerows(reader)

        if len(reader) > 1:
            last_row = reader[-1]
            if len(last_row) >= 5:
                last_csv_ps = last_row[3]
                last_csv_rt = last_row[4]
    except Exception:
        pass

# Membajak OS-Level STDOUT dan STDERR agar log GNU Radio bisa dibaca
pipe_r, pipe_w = os.pipe()
original_stdout = os.dup(1)
original_stderr = os.dup(2)
os.dup2(pipe_w, 1)
os.dup2(pipe_w, 2)

def log_interceptor_thread():
    """Berjalan di background untuk menangkap, parsing, dan logging C++ GNU Radio"""
    global rds_rt, rds_ps, last_csv_ps, last_csv_rt, tb, current_freq
    
    with os.fdopen(pipe_r, 'r', errors='replace') as f:
        for line in f:
            # Echo kembali ke terminal asli agar log tidak hilang dari layar
            os.write(original_stdout, line.encode('utf-8'))
            
            data_updated = False
            
            # --- PARSING LOG SESUAI FORMAT ---
            if "{1 " in line:
                start = line.find("{1 ") + 3
                end = line.find("}", start)
                if end != -1:
                    rds_ps = line[start:end].strip()
                    data_updated = True
            
            if "{4 " in line:
                start = line.find("{4 ") + 3
                end = line.find("}", start)
                if end != -1:
                    rds_rt = line[start:end].strip()
                    data_updated = True
                    
            if "Radio Text A:" in line:
                rds_rt = line.split("Radio Text A:")[1].strip()
                data_updated = True
            elif "Radio Text B:" in line:
                rds_rt = line.split("Radio Text B:")[1].strip()
                data_updated = True
            if "DEBUG PRINT" in rds_rt or "DEBUG PRINT" in rds_ps:
                data_updated = False
            # --- LOGGING KE CSV (ANTI-DUPLIKASI BERURUTAN) ---
            if data_updated and (rds_ps or rds_rt):
                # Membandingkan data baru dengan memori baris sebelumnya
                if rds_ps != last_csv_ps or rds_rt != last_csv_rt:
                    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    rds_rt_ascii = to_ascii_hex(rds_rt)
                    
                    try:
                        freq_value = ""
                        dbfs_value = ""

                        try:
                            if 'tb' in globals() and tb is not None:
                                freq_value = round(current_freq, 1)
                                dbfs_value = round(tb.relativegain_db.level(), 2)
                        except Exception:
                            freq_value = ""
                            dbfs_value = ""
                        with open(CSV_FILE, mode='a', newline='', encoding='utf-8') as csv_file:
                            writer = csv.writer(csv_file)
                            writer.writerow([timestamp, freq_value, dbfs_value, rds_ps, rds_rt, rds_rt_ascii])
                        
                        # Update memori ke data yang baru saja ditulis
                        last_csv_ps = rds_ps
                        last_csv_rt = rds_rt
                    except Exception as e:
                        os.write(original_stderr, f"[!] Error menulis CSV: {e}\n".encode('utf-8'))

# Menjalankan interceptor sebagai Daemon Thread
threading.Thread(target=log_interceptor_thread, daemon=True).start()

# =========================================================
# KONFIGURASI KEYPAD & LCD
# =========================================================
rows_pins = [18, 23, 24, 25]
cols_pins = [10, 22, 27, 17]

keys = [
    "1", "2", "3", "A",
    "4", "5", "6", "B",
    "7", "8", "9", "C",
    "*", "0", "#", "D"
]

rows = [DigitalOutputDevice(pin) for pin in rows_pins]
cols = [Button(pin, pull_up=False, bounce_time=0.05) for pin in cols_pins]
for row in rows: row.off()

lcd = CharLCD(i2c_expander='PCF8574', address=0x27, port=1, cols=20, rows=4)

# =========================================================
# KONFIGURASI RADIO & STATE
# =========================================================
INITIAL_FREQ = 88.8
STEP = 0.1
MIN_FREQ = 87.5
MAX_FREQ = 108.0

MODE_HOME = "HOME"
MODE_RDS = "RDS"
MODE_MANUAL = "MANUAL"
MODE_TUNE = "TUNE"
MODE_FAV = "FAV"
MODE_VOLUME = "VOLUME"
current_volume = 100

MODE_VOLUME = "VOLUME"
current_volume = 100

def get_volume():
    """Mengambil nilai volume Master ALSA saat ini di lingkungan Systemd."""
    try:
        # Menambahkan 'env' dan 'XDG_RUNTIME_DIR=/run/user/1000'
        cmd = ["sudo", "-u", "kelompok21", "env", "XDG_RUNTIME_DIR=/run/user/1000", "amixer", "sget", "Master"]
        res = subprocess.check_output(cmd).decode('utf-8')
        start = res.find('[') + 1
        end = res.find('%', start)
        if start > 0 and end > start:
            return int(res[start:end])
        return 100
    except Exception as e:
        print(f"[!] Gagal baca volume: {e}")
        return 100

def set_volume(vol):
    """Menyetel volume Master ALSA di lingkungan Systemd."""
    if vol < 0: vol = 0
    if vol > 100: vol = 100
    try:
        # Menambahkan 'env' dan 'XDG_RUNTIME_DIR=/run/user/1000'
        cmd = ["sudo", "-u", "kelompok21", "env", "XDG_RUNTIME_DIR=/run/user/1000", "amixer", "sset", "Master", f"{vol}%"]
        subprocess.run(cmd, check=False, stdout=subprocess.DEVNULL)
    except Exception as e:
        print(f"[!] Gagal set volume: {e}")
    return vol

mode = MODE_HOME
manual_buffer = ""
current_freq = INITIAL_FREQ
last_key_pressed = []

last_activity_time = time.time()
last_rds_refresh = 0
IDLE_TIMEOUT = 10.0  

scanned_stations = []
scanned_idx = 0

# =========================================================
# SISTEM PENYIMPANAN PERSISTEN (JSON)
# =========================================================
FAV_FILE = "favorites.json"
favorites = []
fav_selected_idx = 0

STATION_FILE = "/home/kelompok21/Downloads/cd/station.json"


def load_favorites():
    global favorites
    if os.path.exists(FAV_FILE):
        try:
            with open(FAV_FILE, "r") as file:
                favorites = json.load(file)
        except json.JSONDecodeError:
            favorites = []
        except Exception as e:
            print(f"[!] Gagal memuat JSON Favorit: {e}")
            favorites = []
    else:
        favorites = []

def save_favorites():
    with open(FAV_FILE, "w") as file:
        json.dump(favorites, file)

def load_stations():
    global scanned_stations, scanned_idx
    if os.path.exists(STATION_FILE):
        try:
            with open(STATION_FILE, "r") as file:
                scanned_stations = json.load(file)
            scanned_idx = 0
        except json.JSONDecodeError:
            scanned_stations = []
        except Exception as e:
            print(f"[!] Gagal memuat JSON Station: {e}")
            scanned_stations = []
    else:
        scanned_stations = []

# =========================================================
# FUNGSI LCD DENGAN LAYOUT PRESISI
# =========================================================
def lcd_show(lines):
    lcd.clear()
    for i, text in enumerate(lines[:4]):
        lcd.cursor_pos = (i, 0)
        lcd.write_string(f"{text:<20}"[:20])

def show_rds():
    """Layout RDS menyesuaikan grid yang diminta: RT Dinamis, Freq & PS Mutlak"""
    # 1. Siapkan data, pastikan RT memiliki setidaknya 64 karakter (padding spasi)
    rt_padded = rds_rt.ljust(64)
    
    # 2. Baris 1 sampai 3 didedikasikan penuh untuk karakter RT
    line1 = rt_padded[0:20]
    line2 = rt_padded[20:40]
    line3 = rt_padded[40:60]
    
    # 3. Baris 4: Kombinasi RT[60-64], Spasi, Frekuensi, Spasi, PS[0-6]
    rt_part = f"{rt_padded[60:64]:<4}"
    freq_part = f"{current_freq:>5.1f}MHz" # Format 8 karakter absolut
    ps_part = f"{rds_ps:<6}"[:6]           # Memotong/padding PS jadi tepat 6 karakter
    
    line4 = f"{rt_part} {freq_part} {ps_part}"
    
    lcd_show([line1, line2, line3, line4])

def show_home():
    lcd_show([
        "-- FM RDS RECEIVER -",
        "A:Manual B:Navigasi ",
        "C:Favorit D:Mode RDS",
        "#: Volume           "
    ])

def show_volume():
    lcd_show([
        "-- KONTROL VOLUME --",
        f"Level Volume: {current_volume}%",
        "2/8:+1/-1  4/6:+5/-5",
        "D:Home              "
    ])

def show_manual():
    lcd_show([
        "- MANUAL FREQUENCY -",
        f"Input: {manual_buffer}_",
        "#:Ent A:Del B:Rst   ",
        "C:Fav D:Home        "
    ])

def show_tune():
    status_scan = f"[{scanned_idx+1}/{len(scanned_stations)}]" if scanned_stations else "[Kosong]"
    lcd_show([
        "- NAVIGASI & Scan -",
        f"Freq: {current_freq:.1f} MHz {status_scan}",
        "2/8:U/D 4/6:N/P",
        "B:Scan C:Fav D:Home "
    ])

def show_fav():
    global fav_selected_idx
    if not favorites:
        lcd_show([
            "-- DAFTAR FAVORIT --",
            "Daftar Kosong!      ",
            "Tambah di Mode A / B",
            "D:Home              "
        ])
    else:
        if fav_selected_idx >= len(favorites):
            fav_selected_idx = max(0, len(favorites) - 1)
        freq_tampil = favorites[fav_selected_idx]
        lcd_show([
            "-- DAFTAR FAVORIT --",
            f"Idx {fav_selected_idx}: {freq_tampil:.1f} MHz",
            "A:Putar C:Hapus     ",
            "0-9:Pilih D:Home    "
        ])

def show_message(line1="", line2="", line3="", line4=""):
    lcd_show([line1, line2, line3, line4])

# =========================================================
# FUNGSI KEYPAD & RADIO
# =========================================================
def read_keypad():
    pressed_keys = []
    for i, row in enumerate(rows):
        row.on()
        sleep(0.01)
        for j, col in enumerate(cols):
            if col.is_pressed:
                index = i * len(cols) + j
                pressed_keys.append(keys[index])
        row.off()
    return pressed_keys

def set_radio_freq(freq):
    global current_freq, tb, rds_rt, rds_ps
    if freq < MIN_FREQ: freq = MIN_FREQ
    if freq > MAX_FREQ: freq = MAX_FREQ
    current_freq = round(freq, 1)
    
    # Reset Teks RDS setiap kali pindah stasiun agar tidak nyangkut
    rds_rt = "Mencari data RDS..."
    rds_ps = ""
    
    if tb is not None:
        tb.set_freq(current_freq)

def perform_scan():
    global tb, scanned_stations, scanned_idx, current_freq
    show_message("SISTEM SIBUK", "Menghentikan Radio..", "Melepas USB Lock", "")
    
    if tb is not None:
        tb.stop()
        tb.wait()
        tb = None
        gc.collect()
        
    show_message("MEMERIKSA USB...", "Menunggu pelepasan", "Perangkat Keras", "")
    hardware_ready = False
    
    for attempt in range(10):
        try:
            print(f"[*] Mencoba akses RTL-SDR (Percobaan {attempt+1}/10)...")
            test_sdr = RtlSdr()
            test_sdr.close()
            hardware_ready = True
            print("[*] RTL-SDR berhasil dibebaskan!")
            break
        except Exception as e:
            print(f"[!] Akses ditolak OS: Menunggu 1 detik... ({e})")
            sleep(1.0)

    if not hardware_ready:
        show_message("SCAN BATAL", "USB Masih Terkunci", "Coba sesaat lagi", "")
        sleep(2)
    else:
        show_message("SCANNING...", "Proses FFT Spektrum", "Mohon Tunggu...", "")
        try:
            scanner = FMBandScanner()
            hasil_baru = scanner.run_scan()
            
            if hasil_baru:
                scanned_stations = hasil_baru
                scanned_idx = 0
                show_message("SCAN SELESAI", f"Ditemukan {len(scanned_stations)}", "Stasiun Valid", "")
            else:
                show_message("SCAN SELESAI", "0 Stasiun Ditemukan", "", "")
        except Exception as e:
            show_message("FATAL ERROR", "Scanner Gagal Eksekusi", str(e)[:20], "")
            sleep(2)
            
    show_message("RESTART RADIO...", "Menghubungkan ulang", "ke GNU Radio", "")
    tb = rds_rx()
    tb.set_freq_offset(0)
    tb.rtlsdr_source_0_0.set_gain(28, 0)
    tb.rtlsdr_source_0_0.set_if_gain(20, 0)
    tb.rtlsdr_source_0_0.set_bb_gain(20, 0)
    
    if scanned_stations:
        set_radio_freq(scanned_stations[scanned_idx])
    else:
        set_radio_freq(current_freq)
        
    tb.start()
    sleep(1.5)

def apply_manual_buffer():
    global manual_buffer
    if not manual_buffer: return
    try:
        freq = float(manual_buffer)
        if MIN_FREQ <= freq <= MAX_FREQ:
            set_radio_freq(freq)
            show_message("Frekuensi diset", f"{current_freq:.1f} MHz", "", "")
            sleep(1)
        else:
            show_message("Freq di luar range", "87.5 - 108.0 MHz", "", "")
            sleep(1.5)
    except ValueError:
        show_message("Format salah", "", "", "")
        sleep(1)
    manual_buffer = ""
    show_manual()

# =========================================================
# MULAI SISTEM
# =========================================================
load_favorites()
load_stations() 

tb = rds_rx()
tb.set_freq_offset(0)
tb.set_freq(INITIAL_FREQ)
tb.rtlsdr_source_0_0.set_gain(28, 0)
tb.rtlsdr_source_0_0.set_if_gain(20, 0)
tb.rtlsdr_source_0_0.set_bb_gain(20, 0)
tb.start()
tb.flowgraph_started.set()

show_home()
last_activity_time = time.time()

print("Sistem radio aktif")

try:
    while True:
        try:
            pressed_keys = read_keypad()

            # LOGIKA TIMEOUT & REFRESH RDS
            if mode != MODE_RDS and (time.time() - last_activity_time > IDLE_TIMEOUT):
                print(f"[AUTO] Idle 10s di Mode {mode} -> Transisi ke RDS")
                mode = MODE_RDS
                manual_buffer = "" 
                show_rds()
                
            # Update layar RDS dengan jeda 0.5 detik agar LCD tidak di-burst data
            if mode == MODE_RDS and (time.time() - last_rds_refresh > 0.5):
                show_rds()
                last_rds_refresh = time.time()

            # PEMROSESAN TOMBOL
            if pressed_keys and pressed_keys != last_key_pressed:
                key = pressed_keys[0]
                print(f"[{mode}] Tombol: {key}")
                last_activity_time = time.time()

                if mode == MODE_RDS:
                    mode = MODE_HOME
                    show_home()
                    last_key_pressed = pressed_keys
                    continue 

                elif mode == MODE_HOME:
                    if key == "A":
                        mode = MODE_MANUAL
                        manual_buffer = ""
                        show_manual()
                    elif key == "B":
                        mode = MODE_TUNE
                        show_tune()
                    elif key == "C":
                        mode = MODE_FAV
                        fav_selected_idx = 0
                        show_fav()
                    elif key == "D":
                        mode = MODE_RDS
                        show_rds()
                    elif key == "#":
                        mode = MODE_VOLUME
                        current_volume = get_volume()
                        show_volume()

                elif mode == MODE_MANUAL:
                    if key in "0123456789":
                        if len(manual_buffer) < 5: manual_buffer += key
                        show_manual()
                    elif key == "*":
                        if "." not in manual_buffer: manual_buffer += "." if manual_buffer else "0."
                        show_manual()
                    elif key == "A":
                        manual_buffer = manual_buffer[:-1]
                        show_manual()
                    elif key == "B":
                        manual_buffer = ""
                        show_manual()
                    elif key == "#":
                        apply_manual_buffer()
                    elif key == "D":
                        mode = MODE_HOME
                        manual_buffer = ""
                        show_home()
                    elif key == "C": 
                        if current_freq not in favorites:
                            if len(favorites) < 10:
                                favorites.append(current_freq)
                                save_favorites()
                                show_message("SUKSES TERSIMPAN", f"{current_freq:.1f} MHz", f"Di Indeks: {len(favorites)-1}", "")
                            else:
                                show_message("MEMORI PENUH", "Hapus fav lama", "di Mode C", "")
                        else:
                            show_message("INFO", f"{current_freq:.1f} MHz", "Sudah ada di Favorit", "")
                        sleep(1.5)
                        show_manual()

                elif mode == MODE_TUNE:
                    if key == "2": 
                        set_radio_freq(current_freq + STEP)
                        show_tune()
                    elif key == "8": 
                        set_radio_freq(current_freq - STEP)
                        show_tune()
                    elif key in ["4", "6"]: 
                        if not scanned_stations:
                            perform_scan()
                        else:
                            if key == "4": 
                                scanned_idx = (scanned_idx - 1) % len(scanned_stations)
                            elif key == "6": 
                                scanned_idx = (scanned_idx + 1) % len(scanned_stations)
                            set_radio_freq(scanned_stations[scanned_idx])
                        show_tune()
                    elif key == "B": 
                        perform_scan()
                        show_tune()
                    elif key == "C": 
                        if current_freq not in favorites:
                            if len(favorites) < 10:
                                favorites.append(current_freq)
                                save_favorites()
                                show_message("SUKSES TERSIMPAN", f"{current_freq:.1f} MHz", f"Di Indeks: {len(favorites)-1}", "")
                            else:
                                show_message("MEMORI PENUH", "Hapus fav lama", "di Mode C", "")
                        else:
                            show_message("INFO", f"{current_freq:.1f} MHz", "Sudah ada di Favorit", "")
                        sleep(1.5)
                        show_tune()
                    elif key == "D":
                        mode = MODE_HOME
                        show_home()

                elif mode == MODE_FAV:
                    if key in "0123456789":
                        idx = int(key)
                        if idx < len(favorites):
                            fav_selected_idx = idx
                        else:
                            show_message("INFO", f"Indeks {idx} kosong", "", "")
                            sleep(1)
                        show_fav()
                    elif key == "A": 
                        if favorites:
                            set_radio_freq(favorites[fav_selected_idx])
                            show_message("MEMUTAR FAVORIT", f"{current_freq:.1f} MHz", "", "")
                            sleep(1)
                        show_fav()
                    elif key == "C":
                        if favorites:
                            del_freq = favorites.pop(fav_selected_idx)
                            save_favorites() 
                            show_message("DIHAPUS DARI FAV", f"{del_freq:.1f} MHz", "", "")
                            sleep(1)
                            if fav_selected_idx >= len(favorites):
                                fav_selected_idx = max(0, len(favorites) - 1)
                        show_fav()
                    elif key == "D": 
                        mode = MODE_HOME
                        show_home()
                
                elif mode == MODE_VOLUME:
                    if key == "2":
                        current_volume = set_volume(current_volume + 1)
                        show_volume()
                    elif key == "8":
                        current_volume = set_volume(current_volume - 1)
                        show_volume()
                    elif key == "6":
                        # Lompat ke kelipatan 5 di atasnya (misal: 16 -> 20)
                        next_vol = (current_volume // 5 + 1) * 5
                        current_volume = set_volume(next_vol)
                        show_volume()
                    elif key == "4":
                        # Lompat ke kelipatan 5 di bawahnya (misal: 16 -> 15, 15 -> 10)
                        next_vol = ((current_volume - 1) // 5) * 5
                        current_volume = set_volume(next_vol)
                        show_volume()
                    elif key == "D":
                        mode = MODE_HOME
                        show_home()

                last_key_pressed = pressed_keys

            if not pressed_keys:
                last_key_pressed = []

            sleep(0.05)
            
        except OSError as e:
            print(f"[!] Glitch Komunikasi I2C/GPIO: {e}")
            sleep(0.5)
            continue

except KeyboardInterrupt:
    print("\n[*] Program dihentikan pengguna")
    
except Exception as e:
    print(f"\n[FATAL] Crash tidak terduga: {e}")

finally:
    print("[*] Membersihkan hardware...")
    try:
        for row in rows: row.off()
        lcd.clear()
    except Exception:
        pass
        
    if 'tb' in globals() and tb is not None:
        print("[*] Mematikan GNU Radio...")
        tb.stop()
        tb.wait()
        print("[*] Radio dimatikan.")