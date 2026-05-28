# ==========================================
# 1. LIBRARY
# ==========================================
import subprocess
import sys
import os
import mysql.connector
from datetime import datetime
import re
import wave
import soundfile as sf
import numpy as np
from scipy.signal import resample
import pyttsx3 
import threading 

# ==========================================
# 2. KONFIGURASI DATABASE DAN LOKASI FILE
# ==========================================
DB_HOST = "localhost"
DB_USER = "root"      
DB_PASS = ""          
DB_NAME = "ews_database"

BASE_DIR = "C:/Users/fathi/Downloads/final tx cd/"

TX_FILE      = os.path.join(BASE_DIR, "rds_tx.py").replace("\\", "/")
GRC_FILE     = os.path.join(BASE_DIR, "rds_tx.grc").replace("\\", "/")

AUDIO_NORMAL = os.path.join(BASE_DIR, "siaran_musik_normal.wav").replace("\\", "/")
TEMP_AUDIO   = os.path.join(BASE_DIR, "temp_siaran_ews_utuh.wav").replace("\\", "/")
FILE_AI_TTS  = os.path.join(BASE_DIR, "suara_ai.wav").replace("\\", "/")

tx_process = None

# ==========================================
# 3. DUMMY AUDIO (JIKA FILE AUDIO UTAMA TIDAK DITEMUKAN)
# ==========================================
def pastikan_file_audio_ada(jalur_file):
    if not os.path.exists(jalur_file):
        try:
            samplerate, durasi = 48000, 5
            data_hening = np.zeros((samplerate * durasi, 2), dtype=np.int16)
            sf.write(jalur_file, data_hening, samplerate, subtype='PCM_16')
        except:
            pass

# ==========================================
# 4. AUDIO AI TEXT-TO-SPEECH
# ==========================================
def generate_suara_ai(teks, file_output):
    try:
        engine = pyttsx3.init()
        voices = engine.getProperty('voices')
        for voice in voices:
            if 'Indonesian' in voice.name or 'Andika' in voice.name or 'Gadis' in voice.name or 'id-ID' in voice.id:
                engine.setProperty('voice', voice.id)
                break
                
        teks_bersih = teks.replace('\n', ' ')
        
        jumlah_kata = len(teks_bersih.split())
        jumlah_koma = teks_bersih.count(',')
        jumlah_titik = teks_bersih.count('.')
        
        estimasi_waktu_jeda = (jumlah_koma * 0.3) + (jumlah_titik * 0.8)
        waktu_bicara_murni = 120.0 - estimasi_waktu_jeda
        if waktu_bicara_murni < 60.0: waktu_bicara_murni = 60.0 

        wpm_kalkulasi = int((jumlah_kata / (waktu_bicara_murni / 60.0)) * 1.3)
        final_wpm = max(150, min(wpm_kalkulasi, 260))

        engine.setProperty('rate', final_wpm) 
        engine.setProperty('volume', 1.0)
        
        raw_file = "raw_tts_temp.wav"
        engine.save_to_file(teks_bersih, raw_file)
        engine.runAndWait()

        data, fs = sf.read(raw_file)
        if len(data.shape) > 1: data = data[:, 0]

        if fs != 48000:
            data = resample(data, int(len(data) * 48000 / fs))
        data_kanan = data * 0.5
        data_stereo = np.column_stack((data, data_kanan))
        sf.write(file_output, data_stereo, 48000, subtype='PCM_16')
        
        if os.path.exists(raw_file): os.remove(raw_file)
        return True
    except Exception as e:
        print(f"Error AI Voice: {e}")
        return False

def proses_perulangan_audio(file_input, file_output, jumlah_loop, jeda_detik):
    if not os.path.exists(file_input): return False
    try:
        with wave.open(file_input, 'rb') as w_in:
            p, f = w_in.getparams(), w_in.readframes(w_in.getnframes())
            
        with wave.open(file_output, 'wb') as w_out:
            w_out.setparams(p)
            
            for _ in range(jumlah_loop): 
                w_out.writeframes(f)
                
            chunk_size_1_detik = p.framerate 
            hening_chunk = b'\x00' * (chunk_size_1_detik * p.sampwidth * p.nchannels)
            
            for _ in range(int(jeda_detik)):
                w_out.writeframes(hening_chunk)
                
        return True
    except Exception as e: 
        print(f"Error membuat audio EWS: {e}")
        return False

def hitung_durasi_wav(jalur_file):
    with wave.open(jalur_file, 'rb') as w:
        return w.getnframes() / float(w.getframerate())

# ==========================================
# 5. MODUL DATABASE DAN GRC PARSER
# ==========================================
def ekstrak_konfigurasi_gnuradio():
    cfg = {"pty_locale": "Unknown", "pty": "Unknown", "ms_mode": "Unknown", "ps_name": "EWS", "af1": "88e6", "tp_flag": "False", "ta_flag": "False", "pi_country": "Unknown", "pi_coverage": "Unknown", "pi_ref_num": "Unknown"}
    try:
        if not os.path.exists(GRC_FILE): 
            print(f"File konfigurasi GNU Radio ({GRC_FILE}) tidak ditemukan.")
            return cfg
            
        with open(GRC_FILE, "r", encoding="utf-8") as f: 
            c = f.read()
            
        def get_val(p): 
            m = re.search(p, c)
            return m.group(1).strip().strip("'\"") if m else "Unknown"

        cfg["ps_name"]    = get_val(r"\bps:\s*([^\n\r]+)")
        cfg["af1"]        = get_val(r"\baf1:\s*([^\n\r]+)")
        cfg["pi_ref_num"] = get_val(r"\bpi.*?ref.*?:\s*([^\n\r]+)")
        cfg["tp_flag"]    = get_val(r"\btp:\s*([^\n\r]+)")
        cfg["ta_flag"]    = get_val(r"\bta:\s*([^\n\r]+)")
        cfg["ms_mode"]    = "Music" if get_val(r"\bms:\s*([^\n\r]+)") == "1" else "Speech"
        cfg["pty_locale"] = "Europe" if get_val(r"\bpty_locale:\s*([^\n\r]+)") == "1" else "North America"
        
        pty_val = get_val(r"\bpty:\s*([^\n\r]+)")
        pty_map = {
            "0": "Undefined", "1": "News", "2": "Current Affairs / Information", 
            "3": "Information / Sports", "4": "Sport / Talk", "5": "Education / Rock", 
            "6": "Drama / Classic Rock", "7": "Culture / Adult Hits", "8": "Science / Soft Rock", 
            "9": "Varied / Top 40", "10": "Pop Music / Country", "11": "Rock Music / Oldies", 
            "12": "Easy Listening / Soft", "13": "Light Classical / Nostalgia", 
            "14": "Serious Classical / Jazz", "15": "Other Music / Classical", 
            "16": "Weather / Rhythm & Blues", "17": "Finance / Soft Rhythm & Blues", 
            "18": "Children's Programmes / Language", "19": "Social Affairs / Religious Music", 
            "20": "Religion / Religious Talk", "21": "Phone-In / Personality", 
            "22": "Travel / Public", "23": "Leisure / College", "24": "Jazz Music / Spanish Talk", 
            "25": "Country Music / Spanish Music", "26": "National Music / Hip Hop", 
            "27": "Oldies Music / Unassigned", "28": "Folk Music / Unassigned", 
            "29": "Documentary / Weather", "30": "Alarm Test / Emergency Test", 
            "31": "Alarm / Emergency"
        }
        
        pic_val = get_val(r"\bpi_country_code:\s*([^\n\r]+)")
        country_map = {
            "0": "Other", "1": "DE", "2": "DZ", "3": "AD", "4": "IL", 
            "5": "IT", "6": "BE", "7": "RU", "8": "PS", "9": "AL", 
            "10": "AT", "11": "HU", "12": "MT", "13": "DE", "14": "EG"
        }
        
        cov_val = get_val(r"\bpi_coverage_area:\s*([^\n\r]+)")
        coverage_map = {
            "0":"Local", "1":"International", "2":"National", "3":"Supra-regional",
            "4":"Regional 1", "5":"Regional 2", "6":"Regional 3", "7":"Regional 4",
            "8":"Regional 5", "9":"Regional 6", "10":"Regional 7", "11":"Regional 8",
            "12":"Regional 9", "13":"Regional 10", "14":"Regional 11", "15":"Regional 12"
            }

        cfg["pty"] = pty_map.get(pty_val, pty_val)
        cfg["pi_country"] = country_map.get(pic_val, pic_val)
        cfg["pi_coverage"] = coverage_map.get(cov_val, cov_val)
        
    except Exception as e: 
        print(f"Error menganalisis file GRC: {e}")
    return cfg

def inisialisasi_database():
    try:
        conn = mysql.connector.connect(host=DB_HOST, user=DB_USER, password=DB_PASS)
        crs = conn.cursor()
        crs.execute(f"CREATE DATABASE IF NOT EXISTS {DB_NAME}")
        conn.database = DB_NAME
        crs.execute("""CREATE TABLE IF NOT EXISTS log_transmisi (
            id INT AUTO_INCREMENT PRIMARY KEY, waktu_kirim DATETIME NOT NULL, level_bahaya VARCHAR(50), 
            radiotext VARCHAR(255), file_audio VARCHAR(100), pty_locale VARCHAR(50), pty VARCHAR(50), 
            ms_mode VARCHAR(20), ps_name VARCHAR(50), af1 VARCHAR(50), tp_flag VARCHAR(20),
            ta_flag VARCHAR(20), pi_country VARCHAR(50), pi_coverage VARCHAR(50), pi_ref_num VARCHAR(50))""")
        conn.commit(); crs.close(); conn.close()
    except Exception as e: 
        print(f"Gagal terhubung ke Database MySQL. ({e})")

def catat_log_ke_db(level, teks, audio):
    try:
        g = ekstrak_konfigurasi_gnuradio()
        c = mysql.connector.connect(host=DB_HOST, user=DB_USER, password=DB_PASS, database=DB_NAME)
        crs = c.cursor()
        crs.execute("""INSERT INTO log_transmisi (waktu_kirim, level_bahaya, radiotext, file_audio, pty_locale, pty, ms_mode, ps_name, af1, tp_flag, ta_flag, pi_country, pi_coverage, pi_ref_num) 
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""", 
        (datetime.now().strftime('%Y-%m-%d %H:%M:%S'), level, teks, audio, g["pty_locale"], g["pty"], g["ms_mode"], g["ps_name"], g["af1"], g["tp_flag"], g["ta_flag"], g["pi_country"], g["pi_coverage"], g["pi_ref_num"]))
        c.commit(); crs.close(); c.close()
    except Exception as e: 
        print(f"Gagal menyimpan log ke Database. ({e})")

# ==========================================
# 6. KONTROL PEMANCAR DAN SIKLUS PERIODIK
# ==========================================
ews_stop_event = threading.Event()

def start_transmitter(teks, audio):
    global tx_process
    stop_transmitter() 
        
    tx_process = subprocess.Popen(
        [sys.executable, TX_FILE, "--pesan", teks, "--file-audio", audio],
        stdout=subprocess.DEVNULL, 
        stderr=subprocess.STDOUT
    )

def stop_transmitter():
    global tx_process
    if tx_process is not None:
        tx_process.terminate()
        tx_process.wait()
        tx_process = None

def siklus_ews_otomatis(teks_rbds, file_audio_ews, durasi_total_audio):
    while not ews_stop_event.is_set():
        start_transmitter(teks_rbds, file_audio_ews)
        
        if ews_stop_event.wait(durasi_total_audio - 1.0):
            break 

# ==========================================
# 7. ALUR TAMPILAN PROGRAM UTAMA (DASHBOARD)
# ==========================================
if __name__ == "__main__":
    inisialisasi_database()
    stop_transmitter()
    
    JENIS_BENCANA = {"1": "Banjir", "2": "Gempa Bumi", "3": "Tsunami", "4": "Lainnya"}
    
    LEVEL_BAHAYA = {
        "1": {"nama": "WASPADA", "loop": 3, "jeda": 180}, 
        "2": {"nama": "SIAGA", "loop": 6, "jeda": 120},   
        "3": {"nama": "AWAS", "loop": 9, "jeda": 60}      
    }

    print("\nSISTEM PENYIARAN PERINGATAN BENCANA EWS")

    pastikan_file_audio_ada(AUDIO_NORMAL)
    start_transmitter("RADIO FM NORMAL - CUACA CERAH", AUDIO_NORMAL)
    
    is_updating = False

    try:
        while True:
            if not is_updating:
                cek_dpis = input("\nApakah ada informasi bencana dari DPIS? (y/n): ").lower()
                if cek_dpis != 'y': 
                    continue
            else:
                print("\n--- UPDATE STATUS KEDARURATAN ---")
            
            is_updating = False

            print("\nSilakan pilih jenis bencana:")
            for k, v in JENIS_BENCANA.items(): 
                print(f" {k}. {v}")
            in_jenis = input("Pilihan Anda: ")
            
            if in_jenis not in JENIS_BENCANA: 
                print("Pilihan tidak tersedia.")
                continue
                
            if in_jenis == '4':
                jenis = input("Ketikkan nama bencana lainnya: ")
                if not jenis: jenis = "Bencana Alam" 
            else:
                jenis = JENIS_BENCANA[in_jenis]

            print("\nTetapkan tingkat kedaruratan:")
            for k, v in LEVEL_BAHAYA.items(): 
                print(f" {k}. Status {v['nama']}")
            in_tingkat = input("Pilihan Anda: ")
            
            if in_tingkat not in LEVEL_BAHAYA: 
                print("Pilihan tidak tersedia.")
                continue
            tingkat = LEVEL_BAHAYA[in_tingkat]

            teks_rbds = input(f"Masukkan radiotext RBDS: ")
            if not teks_rbds: 
                teks_rbds = f"STATUS {tingkat['nama']}: BENCANA {jenis.upper()}!"

            teks_ai = input(f"Masukkan kalimat untuk audio: ")
            if not teks_ai: 
                teks_ai = f"Peringatan dini. Status {tingkat['nama']} bencana {jenis}."

            print("\nMembuat audio EWS")
            if not generate_suara_ai(teks_ai, FILE_AI_TTS): 
                continue

            if proses_perulangan_audio(FILE_AI_TTS, TEMP_AUDIO, tingkat['loop'], tingkat['jeda']):
                catat_log_ke_db(f"{tingkat['nama']} - {jenis.upper()}", teks_rbds, "suara_ai.wav")
                
                ews_stop_event.clear()
                
                durasi_total_kombinasi = hitung_durasi_wav(TEMP_AUDIO) 
                
                ews_thread = threading.Thread(
                    target=siklus_ews_otomatis, 
                    args=(teks_rbds, TEMP_AUDIO, durasi_total_kombinasi), 
                    daemon=True
                )
                ews_thread.start()
                
                print(f"\nEWS Aktif (Status {tingkat['nama']})")
                print(f"Jeda EWS selama {tingkat['jeda']//60} menit")
                
                while True:
                    print("\n[OPSI KONTROL EWS]")
                    print("1. EWS Beroperasi Otomatis")
                    print("2. Mengupdate Status Kedaruratan")
                    print("3. Mengembalikan Ke Siaran Normal")
                    
                    opsi = input("Pilihan Anda (1/2/3): ")
                    
                    if opsi == '1':
                        print("\nEWS beroperasi otomatis di latar belakang.")
                        continue
                        
                    elif opsi == '2':
                        ews_stop_event.set()
                        stop_transmitter() 
                        print("\nSiaran EWS dihentikan. Mempersiapkan pembaruan status.")
                        is_updating = True 
                        break 
                        
                    elif opsi == '3':
                        ews_stop_event.set()
                        stop_transmitter()
                        print("\nMengembalikan sistem ke siaran radio normal.")
                        pastikan_file_audio_ada(AUDIO_NORMAL)
                        start_transmitter("RADIO FM NORMAL - CUACA CERAH", AUDIO_NORMAL)
                        break 
                        
                    else:
                        print("Pilihan tidak tersedia.")

    except KeyboardInterrupt: 
        pass
    finally:
        ews_stop_event.set() 
        stop_transmitter()
        for f in [TEMP_AUDIO, FILE_AI_TTS]:
            if os.path.exists(f): os.remove(f)
        print("\nSeluruh pemancar telah dimatikan.")