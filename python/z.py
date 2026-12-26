#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
--------------------------------------------------------------------------------
Script: Adsterra Half-Month Tracker (v5.0)
Author: Wahyu Kurniawan
Date: 2026-02-23
Description:
    Script khusus untuk memantau performa Adsterra dengan sistem split bulan:
    - Periode 1: Tanggal 1 s/d 15
    - Periode 2: Tanggal 16 s/d Akhir Bulan

    [LOGIKA WAKTU - Otomatis GMT]
    - Satu tabel ringkas: pendapatan harian periode ini dalam Dolar dan Rupiah.
    - Atas: kurs, total periode lalu, dan rincian harian hingga kemarin.
    - Bawah: total periode ini, estimasi gaji akhir, dan hari ini (belum final).

Dependencies:
    - requests, colorama
--------------------------------------------------------------------------------
"""

import sys
import json
import time
import requests
import calendar
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Cek kelengkapan library eksternal
try:
    from colorama import init, Fore, Style
    # Inisialisasi colorama agar warna reset otomatis setelah dipanggil
    init(autoreset=True)
except ImportError:
    print("Error: Library belum lengkap.")
    print("pip install colorama requests")
    sys.exit(1)

import adsterra_ui as ui
from adsterra_api import get_cached_api_key, get_with_token_refresh

# ==============================================================================
# 1. KONFIGURASI (HALF-MONTH MODE)
# ==============================================================================

class Config:
    # Kredensial API Adsterra
    API_KEY = get_cached_api_key("62353c425ac1369b6a358b0e44b79377")
    BASE_URL = "https://api3.adsterratools.com/publisher/stats.json"
    USER_AGENT = "WahyuBot/4.0 (HalfMonthMode)"

    # Pengaturan Zona Waktu (GMT = UTC+0)
    # Sangat penting agar pergantian hari sesuai dengan server Adsterra (GMT)
    TZ_GMT = timezone(timedelta(hours=0))

    # Kurs USD -> IDR (tanpa API key), disimpan lokal agar tidak diunduh terus
    KURS_URL = "https://open.er-api.com/v6/latest/USD"
    KURS_CACHE = Path.home() / ".config" / "my-terminal-tools" / "kurs_usd_idr.json"
    KURS_MAX_AGE = 12 * 3600

# ==============================================================================
# 2. PENGELOLA WAKTU & PERIODE
# ==============================================================================

class TimeManager:
    """Kelas khusus untuk menangani logika pembagian tanggal 1-15 dan 16-Akhir Bulan"""

    def __init__(self):
        # Ambil waktu sekarang berdasarkan zona waktu GMT
        self.now = datetime.now(Config.TZ_GMT)
        self.today_date = self.now.date()

    def get_periods(self):
        """
        Menghitung batas tanggal untuk periode saat ini dan periode sebelumnya.
        Mengembalikan dictionary berisi objek datetime.date.
        """
        if self.today_date.day <= 15:
            # --- JIKA HARI INI TANGGAL 1 s/d 15 ---
            # Periode Saat Ini: Tanggal 1 s/d 15 bulan ini
            curr_start = self.today_date.replace(day=1)
            curr_end = self.today_date.replace(day=15)

            # Periode Sebelumnya: Tanggal 16 s/d akhir bulan lalu
            # Cari hari terakhir di bulan lalu dengan mundur 1 hari dari tanggal 1 bulan ini
            last_day_prev_month = curr_start - timedelta(days=1)
            prev_start = last_day_prev_month.replace(day=16)
            prev_end = last_day_prev_month

        else:
            # --- JIKA HARI INI TANGGAL 16 s/d AKHIR BULAN ---
            # Periode Saat Ini: Tanggal 16 s/d akhir bulan ini
            curr_start = self.today_date.replace(day=16)

            # Cari hari terakhir bulan ini menggunakan modul calendar
            _, last_day = calendar.monthrange(self.today_date.year, self.today_date.month)
            curr_end = self.today_date.replace(day=last_day)

            # Periode Sebelumnya: Tanggal 1 s/d 15 bulan ini
            prev_start = self.today_date.replace(day=1)
            prev_end = self.today_date.replace(day=15)

        return {
            "prev_start": prev_start,
            "prev_end": prev_end,
            "curr_start": curr_start,
            "curr_end": curr_end,
            "today": self.today_date
        }

# ==============================================================================
# 3. CLIENT API
# ==============================================================================

class AdsterraClient:
    def __init__(self, api_key):
        self.session = requests.Session()
        self.session.headers.update({
            "X-API-Key": api_key,
            "User-Agent": Config.USER_AGENT,
            "Content-Type": "application/json"
        })

    def get_stats(self, start_date_str, finish_date_str):
        """
        Mengambil data dari Adsterra berdasarkan rentang tanggal string (YYYY-MM-DD).
        """
        params = {
            "start_date": start_date_str,
            "finish_date": finish_date_str,
            "group_by": "date"
        }

        try:
            resp = get_with_token_refresh(self.session, Config.BASE_URL, params=params, timeout=30)

            if resp.status_code == 200:
                return resp.json()
            else:
                print(f"{Fore.RED}[ERROR] HTTP Code: {resp.status_code}")
                print(f"{Fore.RED}[ERROR] Response: {resp.text}")
                return None
        except requests.exceptions.Timeout:
            print(f"{Fore.RED}[CONN] Error: Koneksi Timeout (Lebih dari 30 detik).")
            return None
        except Exception as e:
            print(f"{Fore.RED}[CONN] Error: Terjadi kesalahan sistem -> {e}")
            return None

def get_kurs_idr():
    """
    Mengembalikan (kurs, keterangan). Urutan: cache baru, internet, cache lama.
    Kurs None bila semuanya gagal; nominal Rupiah lalu ditampilkan sebagai "-".
    """
    cached = None
    try:
        data = json.loads(Config.KURS_CACHE.read_text(encoding="utf-8"))
        cached = (float(data["rate"]), float(data["time"]))
    except (OSError, ValueError, KeyError, TypeError):
        pass

    if cached and 0 <= time.time() - cached[1] < Config.KURS_MAX_AGE:
        return cached[0], "kurs tersimpan"

    try:
        # Sengaja tidak memakai session Adsterra agar API key tidak ikut terkirim
        resp = requests.get(Config.KURS_URL, timeout=10)
        resp.raise_for_status()
        rate = float(resp.json()["rates"]["IDR"])
        if rate <= 0:
            raise ValueError("kurs tidak valid")
    except (requests.RequestException, ValueError, KeyError, TypeError):
        if cached:
            tanggal = datetime.fromtimestamp(cached[1]).strftime("%d-%m-%Y")
            return cached[0], f"kurs lama {tanggal}, gagal memperbarui"
        return None, "kurs gagal diambil"

    try:
        Config.KURS_CACHE.parent.mkdir(parents=True, exist_ok=True)
        Config.KURS_CACHE.write_text(json.dumps({"rate": rate, "time": time.time()}), encoding="utf-8")
    except OSError:
        pass
    return rate, "kurs terbaru"

# ==============================================================================
# 4. PEMROSESAN & TAMPILAN LAPORAN
# ==============================================================================

def revenue(item):
    return float(item.get("revenue") or 0.0) if item else 0.0


class ReportFormatter:
    """Mengelompokkan data dan mencetak satu tabel ringkas"""

    def __init__(self, kurs=None, kurs_info=""):
        self.kurs = kurs
        self.kurs_info = kurs_info

    def format_idr(self, val):
        if not self.kurs:
            return "-"
        return f"Rp {ui.num(round(float(val) * self.kurs))}"

    def money_row(self, label, val, color="", imp=None):
        """Baris tabel; imp None berarti impresi dan CPM dikosongkan"""
        imp_str = cpm_str = ""
        if imp is not None:
            imp_str = ui.num(imp)
            cpm_str = ui.usd(val / imp * 1000 if imp > 0 else 0, 3)
        # "Rp" cukup di judul kolom agar tabel tetap sempit
        idr = self.format_idr(val).removeprefix("Rp ")
        return ui.row([label, imp_str, cpm_str, ui.usd(val), idr],
                      [color, color, color or ui.CPM_COLOR, color, color])

    def data_row(self, label, items, color=""):
        return self.money_row(label, sum(map(revenue, items)), color,
                              sum(int(i.get("impression") or 0) for i in items))

    @staticmethod
    def estimate_final(prev_data, curr_data, today_data, periods):
        """
        Estimasi = pendapatan final + hari ini + (rata-rata harian x sisa hari).
        Hari ini belum lengkap, jadi dihitung minimal sebesar rata-rata harian.
        Pada hari pertama periode, rata-rata periode sebelumnya yang dipakai.
        Mengembalikan (estimasi, rata-rata, sumber) atau None bila tak ada data final.
        """
        basis, sumber = (curr_data, "periode ini") if curr_data else (prev_data, "periode sebelumnya")
        if not basis:
            return None
        avg = sum(i.get("revenue", 0.0) for i in basis) / len(basis)
        final = sum(i.get("revenue", 0.0) for i in curr_data)
        today_rev = today_data.get("revenue", 0.0) if today_data else 0.0
        sisa_hari = (periods["curr_end"] - periods["today"]).days
        return final + max(today_rev, avg) + avg * sisa_hari, avg, sumber

    def process_and_show(self, raw_data, periods):
        prev_data, curr_data, today_data = [], [], None
        for item in raw_data.get("items") or []:
            try:
                item_date = datetime.strptime(item.get("date", ""), "%Y-%m-%d").date()
            except ValueError:
                continue
            if item_date == periods["today"]:
                today_data = item
            elif periods["prev_start"] <= item_date <= periods["prev_end"]:
                prev_data.append(item)
            elif periods["curr_start"] <= item_date < periods["today"]:
                curr_data.append(item)

        print()
        if self.kurs:
            print(f" {Fore.YELLOW}{Style.BRIGHT}KURS $1 = {self.format_idr(1)}{Style.RESET_ALL} ({self.kurs_info})")
        else:
            ui.error(f"Rupiah tidak tersedia: {self.kurs_info}")

        start, end = periods["curr_start"], periods["curr_end"]
        ui.title(f"{start.day}-{end.day} {ui.month_name(end.strftime('%Y-%m'))}")

        prev_rev = sum(map(revenue, prev_data))
        hasil = self.estimate_final(prev_data, curr_data, today_data, periods)
        if hasil and prev_rev > 0:
            persen = (hasil[0] - prev_rev) / prev_rev * 100
            panah, warna = ("▲", Fore.GREEN) if persen >= 0 else ("▼", Fore.RED)
            print(f" Estimasi {warna}{panah} {abs(persen):.0f}%{Style.RESET_ALL} dari periode lalu")
        print()

        # Atas: data sebelumnya (total periode lalu, lalu rincian harian)
        rows = []
        if prev_data:
            rows.append(self.data_row("Periode lalu", prev_data))
            rows.append(ui.divider("Harian"))
        rows += [self.data_row(ui.day_label(i["date"]), [i])
                 for i in sorted(curr_data, key=lambda i: i["date"])]

        # Bawah: khusus data terbaru
        rows.append(ui.divider("Total"))
        today_items = [today_data] if today_data else []
        rows.append(self.data_row("Periode ini", curr_data + today_items, Style.BRIGHT))
        if hasil:
            rows.append(self.money_row("ESTIMASI", hasil[0], ui.REV_COLOR))
        headers = ["IMPRESI", "CPM", "DOLAR", "RUPIAH"]
        ui.print_table(["TANGGAL"] + headers, rows)
        today = periods["today"]
        sisa = (end - today).days

        # Hari ini terpisah di paling bawah karena paling sering dicek
        print()
        ui.print_table(["HARI INI"] + headers, [
            self.data_row(ui.day_label(today.isoformat()), today_items, Fore.YELLOW + Style.BRIGHT)])
        print(f" Kurang {sisa} hari" if sisa else " Hari terakhir")
        print()

# ==============================================================================
# 5. EXECUTION BLOCK
# ==============================================================================

if __name__ == "__main__":
    periods = TimeManager().get_periods()

    # Tarik data dari awal periode sebelumnya hingga hari ini
    client = AdsterraClient(Config.API_KEY)
    raw_data = client.get_stats(periods["prev_start"].isoformat(), periods["today"].isoformat())
    if not raw_data:
        sys.exit(1)
    ReportFormatter(*get_kurs_idr()).process_and_show(raw_data, periods)
