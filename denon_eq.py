from flask import Flask, request, jsonify, Response
from flask_cors import CORS
import json
import os
import re
import socket
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
import requests, urllib.parse, time
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__)
CORS(app)

# Receiver address comes from the environment. The port default is the Denon HTTPS API.
RECV_HOST = os.environ.get("DENON_HOST", "").strip()
MASTER_AS_FADER = False
UI_LANGUAGE = "de"
RECV_PORT = int(os.environ.get("DENON_PORT", "10443"))
LISTEN_HOST = os.environ.get("LISTEN_HOST", "0.0.0.0")
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "80"))
RECV_BASE = f"https://{RECV_HOST}:{RECV_PORT}"
PRESET_PATH = Path(os.environ.get("PRESET_PATH", "/var/lib/tx-denon-tools/presets.json"))
SETTINGS_PATH = Path(os.environ.get("SETTINGS_PATH", "/var/lib/tx-denon-tools/settings.json"))
BANDS = ("63", "125", "250", "500", "1k", "2k", "4k", "8k", "16k")
BAND_TAGS = {
    "63": "Eq63Hz",
    "125": "Eq125Hz",
    "250": "Eq250Hz",
    "500": "Eq500Hz",
    "1k": "Eq1kHz",
    "2k": "Eq2kHz",
    "4k": "Eq4kHz",
    "8k": "Eq8kHz",
    "16k": "Eq16kHz",
}
SPEAKER_NAMES = {
    "7": "SBL",
    "8": "SL",
    "0": "FL",
    "1": "C",
    "2": "FR",
    "4": "SR",
    "5": "SBR",
}
SPEAKER_ORDER = ("7", "8", "0", "1", "2", "4", "5")
# Distance indexes follow the receiver speaker-distance page, not the levels page.
DISTANCE_NAMES = {
    "0": "FL",
    "1": "FR",
    "2": "C",
    "3": "SW",
    "4": "SW2",
    "5": "SW3",
    "6": "SW4",
    "7": "SL",
    "8": "SR",
    "9": "SBL",
    "10": "SBR",
    "11": "SB",
    "12": "FWL",
    "13": "FWR",
    "14": "FHL",
    "15": "FHR",
    "16": "FDL",
    "17": "FDR",
    "18": "TFL",
    "19": "TFR",
    "20": "TML",
    "21": "TMR",
    "22": "SDL",
    "23": "SDR",
    "24": "TRL",
    "25": "TRR",
    "26": "SHL",
    "27": "SHR",
    "28": "RHL",
    "29": "RHR",
    "30": "BDL",
    "31": "BDR",
    "32": "CH",
    "33": "TS",
}
DISTANCE_LABEL_ORDER = ("SBL", "SL", "FL", "C", "FR", "SR", "SBR", "SW", "SW2", "SW3", "SW4")
TELNET_DISTANCE_IDS = {
    "FL": "0",
    "FR": "1",
    "C": "2",
    "SW": "3",
    "SW2": "4",
    "SW3": "5",
    "SW4": "6",
    "SL": "7",
    "SR": "8",
    "SBL": "9",
    "SBR": "10",
    "SB": "11",
    "FWL": "12",
    "FWR": "13",
    "FHL": "14",
    "FHR": "15",
    "FDL": "16",
    "FDR": "17",
    "TFL": "18",
    "TFR": "19",
    "TML": "20",
    "TMR": "21",
    "SDL": "22",
    "SDR": "23",
    "TRL": "24",
    "TRR": "25",
    "SHL": "26",
    "SHR": "27",
    "RHL": "28",
    "RHR": "29",
    "BDL": "30",
    "BDR": "31",
    "CH": "32",
    "TS": "33",
}
PAGE_PATH = Path(__file__).with_name("web") / "index.html"
_preset_lock = threading.Lock()
_settings_lock = threading.Lock()

def _clean_host(value) -> str | None:
    host = str(value or "").strip()
    if not host or len(host) > 253 or any(char.isspace() for char in host):
        return None
    if any(char in host for char in "/\\?#:"):
        return None
    return host

def _apply_host(host: str) -> None:
    global RECV_HOST, RECV_BASE
    RECV_HOST = host
    RECV_BASE = f"https://{RECV_HOST}:{RECV_PORT}"

def _clean_language(value) -> str | None:
    language = str(value or "").strip().lower()
    if language in {"de", "en"}:
        return language
    return None

def _load_settings() -> None:
    global MASTER_AS_FADER, UI_LANGUAGE
    if not SETTINGS_PATH.is_file():
        return
    try:
        data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return
    host = _clean_host(data.get("host"))
    if host:
        _apply_host(host)
    MASTER_AS_FADER = bool(data.get("masterAsFader"))
    language = _clean_language(data.get("language"))
    if language:
        UI_LANGUAGE = language

def _save_settings() -> None:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = SETTINGS_PATH.with_suffix(".json.tmp")
    payload = {"host": RECV_HOST, "masterAsFader": MASTER_AS_FADER, "language": UI_LANGUAGE}
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(SETTINGS_PATH)

_load_settings()

# Mapping: unsere dB-Werte (-20..+6) direkt auf Denon-Rohwert (-200..+60)
def db_to_val(db: float) -> int:
    db = float(db)
    if db < -20.0:
        db = -20.0
    if db > 6.0:
        db = 6.0
    return int(round(db * 10.0))

def build_graphic_eq_payload(band_values):
    vals = {k: db_to_val(v) for k, v in band_values.items()}
    xml = (
        "<GraphicEQ><AdjustEQ><Channel>0</Channel>"
        f"<Eq63Hz>{vals['63']}</Eq63Hz>"
        f"<Eq125Hz>{vals['125']}</Eq125Hz>"
        f"<Eq250Hz>{vals['250']}</Eq250Hz>"
        f"<Eq500Hz>{vals['500']}</Eq500Hz>"
        f"<Eq1kHz>{vals['1k']}</Eq1kHz>"
        f"<Eq2kHz>{vals['2k']}</Eq2kHz>"
        f"<Eq4kHz>{vals['4k']}</Eq4kHz>"
        f"<Eq8kHz>{vals['8k']}</Eq8kHz>"
        f"<Eq16kHz>{vals['16k']}</Eq16kHz>"
        "</AdjustEQ></GraphicEQ>"
    )
    return xml

def receiver_request(path, params):
    query = dict(params)
    query["_"] = str(int(time.time() * 1000))
    response = requests.get(f"{RECV_BASE}{path}", params=query, timeout=5, verify=False)
    response.raise_for_status()
    return response.text

def read_graphic_eq():
    ts = str(int(time.time() * 1000))
    url = f"{RECV_BASE}/ajax/audio/get_config?type=10&_={ts}"
    response = requests.get(url, timeout=5, verify=False)
    response.raise_for_status()
    root = ET.fromstring(response.text)
    adjust = None
    for node in root.iter("AdjustEQ"):
        if node.find("Eq63Hz") is not None:
            adjust = node
            break
    if adjust is None:
        raise ValueError("graphic EQ response has no band values")
    bands = {}
    for key, tag in BAND_TAGS.items():
        raw = adjust.findtext(tag)
        if raw is None or raw == "":
            raise ValueError(f"missing {tag}")
        bands[key] = int(raw) / 10.0
    return bands

def read_levels():
    root = ET.fromstring(receiver_request("/ajax/speakers/get_config", {"type": 5}))
    channels = []
    for node in root.iter("Speaker"):
        index = node.attrib.get("index")
        raw = (node.text or "").strip()
        if index is None or raw == "" or node.attrib.get("display") == "1":
            continue
        channels.append({
            "id": str(int(index)),
            "name": SPEAKER_NAMES.get(str(int(index)), f"Kanal {int(index)}"),
            "db": int(raw) / 10.0,
        })
    order = {speaker_id: position for position, speaker_id in enumerate(SPEAKER_ORDER)}
    channels.sort(key=lambda channel: (order.get(channel["id"], len(SPEAKER_ORDER)), int(channel["id"])))
    return channels

def write_levels(values):
    speakers = []
    for key, db in values.items():
        raw = int(round(float(db) * 10))
        speakers.append(f'<Speaker index="{int(key)}">{raw}</Speaker>')
    receiver_request("/ajax/speakers/set_config", {"type": 5, "data": "<List>" + "".join(speakers) + "</List>"})

def _distance_ratio(root) -> float:
    try:
        ratio = float((root.findtext("M2FConvertRatio") or "3000").strip()) / 1000.0
    except (TypeError, ValueError):
        ratio = 3.0
    return ratio if ratio > 0 else 3.0

def _distance_unit_info(unit_code: str, ratio: float) -> dict:
    if unit_code == "2":
        return {
            "unit": "ft",
            "min": 0.0,
            "max": 59.1 if abs(ratio - 3.048) < 0.0001 else 60.0,
            "step": 0.1,
            "decimals": 1,
        }
    if unit_code == "3":
        return {"unit": "ms", "min": 0.0, "max": 50.0, "step": 0.1, "decimals": 1}
    return {"unit": "m", "min": 0.0, "max": 18.0, "step": 0.01, "decimals": 2}

def _raw_to_display(raw: int, unit_code: str, ratio: float) -> float:
    if unit_code == "2":
        if abs(ratio - 3.048) < 0.0001:
            return round(raw / (10.0 * ratio), 1)
        remainder = int(raw % ratio) if ratio else 0
        meters_part = raw - remainder if remainder in {1, 2} else raw
        feet = meters_part / (10.0 * ratio)
        return int(feet * 10.0) / 10.0
    if unit_code == "3":
        return raw / 10.0
    return raw / 100.0

def _display_to_raw(value: float, unit_code: str, ratio: float) -> int:
    if unit_code == "2":
        meters = float(f"{(float(value) / 10.0 * ratio):.2f}")
        raw = int(round(meters * 100.0))
        return min(raw, 1800)
    if unit_code == "3":
        return int(round(float(value) * 10.0))
    return int(round(float(value) * 100.0))

def _sort_distance_channels(channels):
    order = {label: position for position, label in enumerate(DISTANCE_LABEL_ORDER)}
    channels.sort(key=lambda channel: (order.get(channel["name"], len(DISTANCE_LABEL_ORDER)), int(channel["id"])))
    return channels

def _distance_payload(channels, unit_code: str, ratio: float) -> dict:
    info = _distance_unit_info(unit_code, ratio)
    info["channels"] = _sort_distance_channels(channels)
    return info

def _read_distances_ajax():
    root = ET.fromstring(receiver_request("/ajax/speakers/get_config", {"type": 4}))
    unit_code = (root.findtext("Unit") or "1").strip() or "1"
    ratio = _distance_ratio(root)
    channels = []
    for node in root.iter("Speaker"):
        index = node.attrib.get("index")
        raw = (node.text or "").strip()
        if index is None or raw == "" or node.attrib.get("display") == "1":
            continue
        speaker_id = str(int(index))
        channels.append({
            "id": speaker_id,
            "name": DISTANCE_NAMES.get(speaker_id, f"Kanal {int(index)}"),
            "value": _raw_to_display(int(raw), unit_code, ratio),
        })
    if not channels:
        raise ValueError("distance response has no speaker values")
    return _distance_payload(channels, unit_code, ratio)

def _telnet_distance_configured(telnet, speaker_name: str) -> bool:
    config = telnet.get("config") or {}
    spec = next((item for item in SPEAKER_LAYOUT if item["telnet"] == speaker_name or item["id"] == speaker_name), None)
    if spec is None:
        if speaker_name == "SB":
            size = (config.get("SBK") or "").upper()
            return bool(size) and size not in {"NON", "NO"}
        if speaker_name in {"SW2", "SW3", "SW4"}:
            size = (config.get("SWF") or "").upper()
            return size in {"2SP"} or (speaker_name == "SW2" and size in {"YES", "1SP", "2SP"})
        return False
    size = (config.get(spec["config"]) or "").upper()
    if spec["id"] == "SW":
        return size in {"YES", "1SP", "2SP"}
    if spec["config"] == "SBK":
        return bool(size) and size not in {"NON", "NO"}
    return bool(size) and size not in {"NON", "NO"}

def _read_distances_telnet():
    telnet = _telnet_map(_telnet_lines(("SSSDE ?", "SSSPC ?", "SSSDESTP ?")))
    distances = telnet.get("distances") or {}
    channels = []
    for name, raw in distances.items():
        speaker_id = TELNET_DISTANCE_IDS.get(name)
        meters = _distance_m(raw)
        if speaker_id is None or meters is None:
            continue
        if not _telnet_distance_configured(telnet, name):
            continue
        channels.append({
            "id": speaker_id,
            "name": DISTANCE_NAMES.get(speaker_id, name),
            "value": meters,
        })
    if not channels:
        raise ValueError("telnet distance response has no speaker values")
    return _distance_payload(channels, "1", 3.0)

def read_distances():
    try:
        return _read_distances_ajax()
    except Exception:
        return _read_distances_telnet()

def write_distances(values):
    root = ET.fromstring(receiver_request("/ajax/speakers/get_config", {"type": 4}))
    unit_code = (root.findtext("Unit") or "1").strip() or "1"
    ratio = _distance_ratio(root)
    speakers = []
    for key, value in values.items():
        raw = _display_to_raw(value, unit_code, ratio)
        speakers.append(f'<Speaker index="{int(key)}" display="3">{raw}</Speaker>')
    payload = "<Distances><List>" + "".join(speakers) + "</List></Distances>"
    query = {"type": 4, "data": payload, "_": str(int(time.time() * 1000))}
    response = requests.get(f"{RECV_BASE}/ajax/speakers/set_config", params=query, timeout=20, verify=False)
    response.raise_for_status()

def read_volume():
    root = ET.fromstring(receiver_request("/ajax/control/get_config", {"type": 1}))
    zone = root if root.tag == "MainZone" else root.find("MainZone")
    if zone is None:
        raise ValueError("main zone missing")
    return {
        "volume": int(zone.findtext("Volume") or "0") / 10.0,
        "mute": (zone.findtext("Mute") or "") == "1",
    }

def write_volume(volume=None, mute=None):
    # The control API takes a single tag. Wrapping it in MainZone is ignored.
    if volume is not None:
        raw = int(round(float(volume) * 10))
        receiver_request("/ajax/control/set_config", {"type": 1, "data": f"<Volume>{raw}</Volume>"})
    if mute is not None:
        receiver_request("/ajax/control/set_config", {"type": 1, "data": f"<Mute>{1 if mute else 2}</Mute>"})

SIGNAL_CODES = {
    "00": "Kein Signal",
    "01": "Analog",
    "02": "PCM",
    "03": "Dolby Digital",
    "04": "Dolby Digital Plus",
    "05": "Dolby TrueHD",
    "06": "DTS",
    "08": "DTS-HD High Resolution",
    "09": "DTS-HD Master Audio",
    "12": "Dolby Digital",
    "13": "PCM Zero",
    "23": "Dolby Atmos / TrueHD",
    "24": "Dolby Atmos / DD+",
    "25": "Dolby Atmos",
    "32": "DTS:X Master Audio",
}
SPEAKER_LAYOUT = (
    {"id": "FHL", "label": "FHL", "row": "height", "telnet": "FHL", "config": "FRH"},
    {"id": "FHR", "label": "FHR", "row": "height", "telnet": "FHR", "config": "FRH"},
    {"id": "TFL", "label": "TFL", "row": "height", "telnet": "TFL", "config": "TFR"},
    {"id": "TFR", "label": "TFR", "row": "height", "telnet": "TFR", "config": "TFR"},
    {"id": "TML", "label": "TML", "row": "height", "telnet": "TML", "config": "TPM"},
    {"id": "TMR", "label": "TMR", "row": "height", "telnet": "TMR", "config": "TPM"},
    {"id": "FL", "label": "FL", "row": "front", "telnet": "FL", "config": "FRO", "ajax": "0"},
    {"id": "C", "label": "C", "row": "front", "telnet": "C", "config": "CEN", "ajax": "1"},
    {"id": "FR", "label": "FR", "row": "front", "telnet": "FR", "config": "FRO", "ajax": "2"},
    {"id": "SL", "label": "SL", "row": "surround", "telnet": "SL", "config": "SUA", "ajax": "8"},
    {"id": "SR", "label": "SR", "row": "surround", "telnet": "SR", "config": "SUA", "ajax": "4"},
    {"id": "SBL", "label": "SBL", "row": "back", "telnet": "SBL", "config": "SBK", "ajax": "7"},
    {"id": "SBR", "label": "SBR", "row": "back", "telnet": "SBR", "config": "SBK", "ajax": "5"},
    {"id": "SW", "label": "SW", "row": "sub", "telnet": "SW", "config": "SWF"},
)
SIZE_LABELS = {
    "LAR": "Large",
    "SMA": "Small",
    "NON": "None",
    "YES": "Yes",
    "NO": "No",
    "1SP": "1 speaker",
    "2SP": "2 speakers",
}
STEREO_HINTS = ("STEREO", "DIRECT", "PURE DIRECT", "PURE", "VIRTUAL")
OBJECT_HINTS = ("ATMOS", "DTS:X", "DTS X", "AURO")
TELNET_COMMANDS = (
    "PW?",
    "ZM?",
    "Z2?",
    "SI?",
    "MS?",
    "MU?",
    "MV?",
    "SD?",
    "SYSDA ?",
    "SYSMI ?",
    "SSINFAISSIG ?",
    "SSINFAISFOR ?",
    "SSINFAISSUR ?",
    "SSINFAISFSV ?",
    "SSINFAISOFF ?",
    "SSINFAISFLG ?",
    "SSINFAISSTS ?",
    "SSINFSIGRES ?",
    "SSSPC ?",
    "CV?",
    "SSLEV ?",
    "SSSDE ?",
    "SSCFR ?",
    "PSMULTEQ:?",
    "PSDYNEQ?",
    "PSDYNVOL?",
    "PSREFLEV?",
    "ECO?",
    "DIM ?",
    "NSFRN ?",
    "SSINFFRMAVR ?",
    "SSINFFRMDTS ?",
)

def _printable(value: str) -> str:
    return "".join(char for char in value if 32 <= ord(char) <= 126).strip()

def _xml_text(root, path: str) -> str:
    if root is None:
        return ""
    node = root.find(path)
    if node is None or node.text is None:
        return ""
    return node.text.strip()

def _try_xml(path, params):
    try:
        return ET.fromstring(receiver_request(path, params))
    except Exception:
        return None

def _telnet_lines(commands=TELNET_COMMANDS, timeout=2.4):
    if not RECV_HOST:
        return []
    lines = []
    try:
        with socket.create_connection((RECV_HOST, 23), timeout=timeout) as sock:
            sock.settimeout(0.2)
            try:
                sock.recv(4096)
            except socket.timeout:
                pass
            for command in commands:
                sock.sendall((command + "\r").encode("ascii"))
                time.sleep(0.035)
            deadline = time.time() + 1.8
            idle_deadline = time.time() + 0.35
            buffer = b""
            while time.time() < deadline:
                try:
                    chunk = sock.recv(4096)
                except socket.timeout:
                    if buffer and time.time() >= idle_deadline:
                        break
                    continue
                if not chunk:
                    break
                buffer += chunk
                idle_deadline = time.time() + 0.28
            for raw in buffer.split(b"\r"):
                text = raw.decode("latin-1", errors="replace").strip()
                if text:
                    lines.append(text)
    except OSError:
        return lines
    return lines

def _telnet_map(lines):
    mapped = {}
    extras = {
        "cv": {},
        "levels": {},
        "distances": {},
        "config": {},
        "crossovers": {},
        "video": {},
    }
    for line in lines:
        if line.startswith("CV") and line != "CVEND" and " " in line:
            name, value = line[2:].split(" ", 1)
            extras["cv"][name] = value.strip()
            continue
        if line.startswith("SSLEV") and line != "SSLEV END" and " " in line:
            extras["levels"][line[5:line.index(" ")]] = line.split(" ", 1)[1].strip()
            continue
        if line.startswith("SSSDE") and line != "SSSDE END" and " " in line:
            extras["distances"][line[5:line.index(" ")]] = line.split(" ", 1)[1].strip()
            continue
        if line.startswith("SSSPC") and " " in line:
            key = line[5:line.index(" ")]
            value = line.split(" ", 1)[1].strip()
            if value in {"1SP", "2SP"}:
                extras["config"][key + "COUNT"] = value
            else:
                extras["config"][key] = value
            continue
        if line.startswith("SSCFR") and line not in {"SSCFR END", "SSCFR IDV"} and " " in line:
            extras["crossovers"][line[5:line.index(" ")]] = line.split(" ", 1)[1].strip()
            continue
        if line.startswith("SSINFSIGRES "):
            payload = line.split(" ", 1)[1].strip()
            if payload[:1] in {"I", "O"}:
                extras["video"]["in" if payload[0] == "I" else "out"] = payload[1:].strip()
            continue
        if line.startswith("SSINFAISFOR "):
            mapped["inputFormat"] = _printable(line.split(" ", 1)[1])
            continue
        prefixes = (
            ("SSINFAISSIG ", "signalCode"),
            ("SSINFAISSUR ", "inputSurround"),
            ("SSINFAISFSV ", "sampleRate"),
            ("SSINFAISOFF ", "dialogNorm"),
            ("SSINFAISFLG ", "signalFlag"),
            ("SSINFAISSTS ", "inputStatus"),
            ("SYSDA ", "detectedAudio"),
            ("SYSMI ", "inputMode"),
            ("SSINFFRMAVR ", "firmware"),
            ("SSINFFRMDTS ", "dts"),
            ("NSFRN ", "model"),
            ("PSMULTEQ:", "multEq"),
            ("PSDYNEQ ", "dynamicEq"),
            ("PSDYNVOL ", "dynamicVol"),
            ("PSREFLEV ", "refLevel"),
            ("DIM ", "dimmer"),
            ("ECO", "eco"),
            ("MVMAX ", "volumeMax"),
        )
        matched = False
        for prefix, key in prefixes:
            if line.startswith(prefix):
                mapped[key] = _printable(line[len(prefix):])
                matched = True
                break
        if matched:
            continue
        if line in {"PWON", "PWSTANDBY"}:
            mapped["power"] = line == "PWON"
        elif line in {"ZMON", "ZMOFF"}:
            mapped["zone"] = line == "ZMON"
        elif line in {"Z2ON", "Z2OFF"}:
            mapped["zone2"] = line == "Z2ON"
        elif line.startswith("Z2") and line not in {"Z2MUON", "Z2MUOFF", "Z2ON", "Z2OFF"} and " " not in line:
            rest = line[2:]
            if rest.isdigit():
                mapped["zone2Volume"] = int(rest) / (10.0 if len(rest) == 3 else 1.0)
            else:
                mapped["zone2Source"] = rest
        elif line.startswith("SI") and not line.startswith("SID"):
            mapped["source"] = line[2:]
        elif line.startswith("MS"):
            mapped["soundMode"] = line[2:]
        elif line in {"MUON", "MUOFF"}:
            mapped["mute"] = line == "MUON"
        elif line.startswith("MV") and line[2:].isdigit():
            raw = line[2:]
            mapped["volume"] = int(raw) / (10.0 if len(raw) == 3 else 1.0)
        elif line.startswith("SD"):
            mapped["digitalIn"] = line[2:]
    mapped.update(extras)
    return mapped

def _appcommand(name: str):
    if not RECV_HOST:
        return None
    body = (
        '<?xml version="1.0" encoding="utf-8"?>'
        f'<tx><cmd id="3"><name>{name}</name></cmd></tx>'
    )
    try:
        response = requests.post(
            f"http://{RECV_HOST}:8080/goform/AppCommand0300.xml",
            data=body,
            headers={"Content-Type": "text/xml"},
            timeout=4,
        )
        response.raise_for_status()
        return ET.fromstring(response.text)
    except Exception:
        return None

def _active_speaker_map():
    root = _appcommand("GetActiveSpeaker")
    speakers = {}
    if root is None:
        return speakers
    for node in root.iter("listvalue"):
        channel = (node.findtext("param") or node.findtext("name") or "").strip().upper()
        control = (node.attrib.get("control") or node.findtext("control") or "").strip()
        if not channel:
            text = (node.text or "").strip().upper()
            channel = text
        if channel:
            speakers[channel] = control or "1"
    if not speakers:
        for node in root.iter("param"):
            channel = (node.attrib.get("name") or "").strip().upper()
            control = (node.attrib.get("control") or (node.text or "")).strip()
            if channel:
                speakers[channel] = control or "1"
    return speakers

def _level_db(raw) -> float | None:
    try:
        number = int(str(raw).strip())
    except (TypeError, ValueError):
        return None
    if number >= 100:
        return (number - 500) / 10.0
    return float(number - 50)

def _distance_m(raw) -> float | None:
    digits = re.sub(r"[^0-9]", "", str(raw or ""))
    if not digits:
        return None
    return int(digits) / 100.0

def _is_stereo_mode(sound_mode: str) -> bool:
    text = (sound_mode or "").upper()
    if "MULTI CH STEREO" in text or "MCH STEREO" in text:
        return False
    return any(hint in text for hint in STEREO_HINTS)

def _is_object_audio(*parts) -> bool:
    text = " ".join(part or "" for part in parts).upper()
    return any(hint in text for hint in OBJECT_HINTS)

def _configured_speakers(telnet, ajax_levels):
    configured = set()
    config = telnet.get("config") or {}
    cv = telnet.get("cv") or {}
    for speaker in SPEAKER_LAYOUT:
        size = (config.get(speaker["config"]) or "").upper()
        if speaker["id"] in cv or speaker["telnet"] in cv:
            configured.add(speaker["id"])
        elif speaker["id"] == "SW" and size in {"YES", "1SP", "2SP"}:
            configured.add("SW")
        elif size and size not in {"NON", "NO"} and speaker["id"] != "SW":
            if speaker["config"] == "SBK" and speaker["id"] in {"SBL", "SBR"}:
                if (config.get("SBK") or "").upper() != "NON":
                    configured.add(speaker["id"])
            elif speaker["config"] != "SBK":
                configured.add(speaker["id"])
    if ajax_levels:
        for channel in ajax_levels:
            name = SPEAKER_NAMES.get(channel["id"])
            if name:
                configured.add(name)
    return configured

def _input_channels(telnet, source_signal: str):
    layout = telnet.get("inputFormat") or ""
    match = re.search(r"(\d)/(\d)/\.(\d)", layout)
    if match:
        front, surround, lfe = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        channels = set()
        if front >= 1:
            channels.add("FL")
        if front >= 2:
            channels.add("FR")
        if front >= 3:
            channels.add("C")
        if surround >= 2:
            channels.update({"SL", "SR"})
        if surround >= 4:
            channels.update({"SBL", "SBR"})
        if lfe:
            channels.add("SW")
        return channels, layout
    blob = " ".join([
        layout,
        source_signal or "",
        telnet.get("detectedAudio") or "",
        telnet.get("inputSurround") or "",
        SIGNAL_CODES.get(telnet.get("signalCode") or "", ""),
    ]).upper()
    if _is_object_audio(blob):
        return None, layout or telnet.get("detectedAudio") or source_signal
    if any(token in blob for token in ("7.1", "7CH", "7 CH")):
        return {"FL", "FR", "C", "SW", "SL", "SR", "SBL", "SBR"}, layout
    if any(token in blob for token in ("5.1", "5CH", "5 CH")):
        return {"FL", "FR", "C", "SW", "SL", "SR"}, layout
    if any(token in blob for token in ("PCM", "ANALOG", "STEREO", "2.0", "2CH")):
        return {"FL", "FR"}, layout
    return None, layout

def read_decoder():
    info = _try_xml("/ajax/info/get_config", {"type": 1})
    video = _try_xml("/ajax/info/get_config", {"type": 3})
    general = _try_xml("/ajax/general/get_config", {"type": 12})
    control = _try_xml("/ajax/control/get_config", {"type": 1})
    zone2 = _try_xml("/ajax/control/get_config", {"type": 2})
    levels_root = _try_xml("/ajax/speakers/get_config", {"type": 5})
    telnet = _telnet_map(_telnet_lines())
    active_map = _active_speaker_map()

    ajax_levels = []
    if levels_root is not None:
        for node in levels_root.iter("Speaker"):
            index = node.attrib.get("index")
            raw = (node.text or "").strip()
            if index is None or raw == "" or node.attrib.get("display") == "1":
                continue
            ajax_levels.append({"id": str(int(index)), "db": int(raw) / 10.0})

    source = _xml_text(info, "Source") or _xml_text(general, "Zone/MainZone/SelectSource") or telnet.get("source") or ""
    signal = _xml_text(info, "Signal") or _xml_text(general, "Audio/InputSignal") or telnet.get("detectedAudio") or ""
    sound = _xml_text(info, "Sound") or _xml_text(general, "Audio/SoundMode") or telnet.get("soundMode") or telnet.get("inputMode") or ""
    sample = _xml_text(general, "Audio/SampleRate") or ((telnet.get("sampleRate") or "") + ("Hz" if telnet.get("sampleRate") else ""))
    if sample.endswith("K") and "Hz" not in sample:
        sample = sample.replace("K", " kHz")
    volume = None
    mute = telnet.get("mute")
    power = telnet.get("power")
    zone_on = telnet.get("zone")
    if control is not None:
        zone = control if control.tag == "MainZone" else control.find("MainZone")
        if zone is not None:
            try:
                volume = int(zone.findtext("Volume") or "0") / 10.0
            except ValueError:
                volume = None
            mute = (zone.findtext("Mute") or "") == "1"
            power = (zone.findtext("Power") or "") == "1"
            if not sound:
                sound = (zone.findtext("SoundMode") or "").strip()
    if volume is None:
        volume = telnet.get("volume")

    configured = _configured_speakers(telnet, ajax_levels)
    input_channels, input_layout = _input_channels(telnet, signal)
    stereo_mode = _is_stereo_mode(sound)
    no_signal = (telnet.get("signalCode") in {"00", "13"}) or signal.upper() in {"", "UNKNOWN", "UNLOCK", "NONE"}
    playing = bool(power) and bool(zone_on if zone_on is not None else True) and not bool(mute) and not no_signal
    activity_source = "receiver" if active_map else "derived"

    speakers = []
    for spec in SPEAKER_LAYOUT:
        speaker_id = spec["id"]
        is_configured = speaker_id in configured
        receiver_state = active_map.get(speaker_id) or active_map.get(spec["telnet"])
        if receiver_state is not None:
            active = receiver_state == "2"
            present = receiver_state in {"1", "2"}
            is_configured = is_configured or present
        elif not is_configured or not playing:
            active = False
        elif stereo_mode:
            active = speaker_id in {"FL", "FR"} or (speaker_id == "SW" and is_configured)
        else:
            active = True
        input_present = None if input_channels is None else speaker_id in input_channels
        ajax_id = spec.get("ajax")
        level = None
        if ajax_id:
            found = next((item["db"] for item in ajax_levels if item["id"] == ajax_id), None)
            level = found
        if level is None:
            level = _level_db((telnet.get("levels") or {}).get(spec["telnet"]))
        speakers.append({
            "id": speaker_id,
            "label": spec["label"],
            "row": spec["row"],
            "configured": is_configured,
            "active": bool(active and is_configured),
            "input": input_present,
            "level": level,
            "distance": _distance_m((telnet.get("distances") or {}).get(spec["telnet"])),
            "size": SIZE_LABELS.get((telnet.get("config") or {}).get(spec["config"], ""), (telnet.get("config") or {}).get(spec["config"])),
        })

    layout_count = sum(1 for speaker in speakers if speaker["configured"] and speaker["id"] != "SW")
    has_sub = any(speaker["configured"] and speaker["id"] == "SW" for speaker in speakers)
    heights = sum(1 for speaker in speakers if speaker["configured"] and speaker["row"] == "height")
    layout = f"{layout_count}.{1 if has_sub else 0}"
    if heights:
        layout += f".{heights}"

    video_in = _xml_text(video, "Resolution/Input") or (telnet.get("video") or {}).get("in") or ""
    video_out = _xml_text(video, "Resolution/Output") or (telnet.get("video") or {}).get("out") or ""
    zone2_power = None
    zone2_volume = None
    zone2_mute = None
    zone2_source = telnet.get("zone2Source") or _xml_text(general, "Zone/Zone2/SelectSource")
    if zone2 is not None:
        zone2_power = (zone2.findtext("Power") or "") == "1"
        try:
            zone2_volume = int(zone2.findtext("Volume") or "0") / 10.0
        except ValueError:
            zone2_volume = telnet.get("zone2Volume")
        zone2_mute = (zone2.findtext("Mute") or "") == "1"

    reachable = any([info is not None, general is not None, control is not None, bool(telnet)])
    if not reachable:
        raise ValueError("receiver unreachable")

    return {
        "source": source,
        "signal": signal,
        "soundMode": sound,
        "sampleRate": sample.strip(),
        "volume": volume,
        "mute": bool(mute),
        "power": bool(power) if power is not None else None,
        "zone": bool(zone_on) if zone_on is not None else None,
        "layout": layout,
        "activitySource": activity_source,
        "objectAudio": _is_object_audio(signal, sound, telnet.get("detectedAudio"), telnet.get("inputFormat")),
        "inputLayout": input_layout,
        "speakers": speakers,
        "input": {
            "signal": signal,
            "format": telnet.get("inputFormat") or _xml_text(general, "Audio/Format"),
            "surround": telnet.get("inputSurround") or "",
            "sampleRate": sample.strip(),
            "signalCode": telnet.get("signalCode") or "",
            "signalName": SIGNAL_CODES.get(telnet.get("signalCode") or "", ""),
            "dialogNorm": telnet.get("dialogNorm") or "",
            "flag": telnet.get("signalFlag") or "",
            "status": telnet.get("inputStatus") or "",
            "digitalIn": telnet.get("digitalIn") or "",
            "mode": telnet.get("inputMode") or "",
        },
        "video": {
            "input": video_in,
            "output": video_out,
            "hdrIn": _xml_text(video, "HDR/Input") or _xml_text(general, "Video/HDMISignalInfo/HDR"),
            "hdrOut": _xml_text(video, "HDR/Output"),
            "colorSpace": _xml_text(video, "ColorSpace/Input") or _xml_text(general, "Video/HDMISignalInfo/ColorSpace"),
            "pixelDepth": _xml_text(video, "PixelDepth/Input") or _xml_text(general, "Video/HDMISignalInfo/PixelDepth"),
            "monitorHdr": _xml_text(general, "Video/HDMIMonitor/HDR"),
        },
        "zone2": {
            "power": zone2_power if zone2_power is not None else telnet.get("zone2"),
            "source": zone2_source,
            "volume": zone2_volume,
            "mute": zone2_mute,
        },
        "audyssey": {
            "multEq": telnet.get("multEq") or "",
            "dynamicEq": telnet.get("dynamicEq") or "",
            "dynamicVolume": telnet.get("dynamicVol") or "",
            "refLevel": telnet.get("refLevel") or "",
        },
        "receiver": {
            "model": telnet.get("model") or "",
            "firmware": telnet.get("firmware") or _xml_text(general, "Firmware/Version"),
            "dts": telnet.get("dts") or _xml_text(general, "Firmware/DTSVersion"),
            "eco": telnet.get("eco") or "",
            "dimmer": telnet.get("dimmer") or "",
            "volumeMax": telnet.get("volumeMax") or "",
        },
        "setup": {
            "front": SIZE_LABELS.get((telnet.get("config") or {}).get("FRO", ""), ""),
            "center": SIZE_LABELS.get((telnet.get("config") or {}).get("CEN", ""), ""),
            "surround": SIZE_LABELS.get((telnet.get("config") or {}).get("SUA", ""), ""),
            "surroundBack": SIZE_LABELS.get((telnet.get("config") or {}).get("SBK", ""), ""),
            "subwoofer": SIZE_LABELS.get((telnet.get("config") or {}).get("SWF", ""), ""),
            "crossovers": telnet.get("crossovers") or {},
        },
    }

def send_to_receiver(payload_xml):
    encoded = urllib.parse.quote(payload_xml, safe='')
    ts = str(int(time.time() * 1000))
    url = f"{RECV_BASE}/ajax/audio/set_config?type=10&data={encoded}&_={ts}"
    try:
        r = requests.get(url, timeout=5, verify=False)
        return {"url": url, "status_code": r.status_code, "text": r.text}
    except Exception as e:
        return {"url": url, "error": str(e)}

@app.route("/eq", methods=["GET"])
def get_eq():
    if not RECV_HOST:
        return jsonify({"error": "receiver not configured"}), 503
    try:
        bands = read_graphic_eq()
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify({"bands": bands})

@app.route("/levels", methods=["GET"])
def get_levels():
    if not RECV_HOST:
        return jsonify({"error": "receiver not configured"}), 503
    try:
        channels = read_levels()
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify({"channels": channels, "min": -12, "max": 12, "step": 0.5})

@app.route("/levels", methods=["POST"])
def post_levels():
    cleaned = _clean_levels(request.get_json(silent=True))
    if cleaned is None:
        return jsonify({"error": "invalid levels"}), 400
    try:
        write_levels(cleaned)
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify({"ok": True})

@app.route("/distances", methods=["GET"])
def get_distances():
    if not RECV_HOST:
        return jsonify({"error": "receiver not configured"}), 503
    try:
        payload = read_distances()
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify(payload)

@app.route("/distances", methods=["POST"])
def post_distances():
    cleaned = _clean_distances(request.get_json(silent=True))
    if cleaned is None:
        return jsonify({"error": "invalid distances"}), 400
    try:
        write_distances(cleaned)
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify({"ok": True})

@app.route("/decoder", methods=["GET"])
def get_decoder():
    if not RECV_HOST:
        return jsonify({"error": "receiver not configured"}), 503
    try:
        payload = read_decoder()
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify(payload)

@app.route("/volume", methods=["GET"])
def get_volume():
    if not RECV_HOST:
        return jsonify({"error": "receiver not configured"}), 503
    try:
        state = read_volume()
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify(state)

@app.route("/volume", methods=["POST"])
def post_volume():
    data = request.get_json(silent=True) or {}
    volume = data.get("volume")
    mute = data.get("mute")
    if volume is None and mute is None:
        return jsonify({"error": "invalid volume"}), 400
    try:
        if volume is not None:
            volume = float(volume)
            if volume < 0 or volume > 98:
                return jsonify({"error": "invalid volume"}), 400
        if mute is not None:
            mute = bool(mute)
        write_volume(volume=volume, mute=mute)
    except Exception:
        return jsonify({"error": "receiver unreachable"}), 502
    return jsonify({"ok": True})

@app.route("/set_eq", methods=["POST"])
def set_eq():
    data = request.get_json() or {}
    xml = build_graphic_eq_payload(data)
    result = send_to_receiver(xml)
    print("=== SEND TO RECEIVER ===")
    print("URL:", result.get("url"))
    if "error" in result:
        print("Error:", result["error"])
    else:
        print("HTTP", result.get("status_code"))
        print("Response (truncated):", result.get("text","")[:500])
    print("========================")
    return jsonify({"sent_xml": xml, "receiver": result})

def _clean_preset_name(name: str) -> str | None:
    name = (name or "").strip()
    if not name or len(name) > 80:
        return None
    if any(char in name for char in "/\\\x00"):
        return None
    return name


def _clean_bands(data) -> dict | None:
    if not isinstance(data, dict):
        return None
    cleaned = {}
    for key in BANDS:
        if key not in data:
            return None
        try:
            value = float(data[key])
        except (TypeError, ValueError):
            return None
        if value < -20.0 or value > 6.0:
            return None
        cleaned[key] = value
    return cleaned


def _clean_levels(data) -> dict | None:
    if not isinstance(data, dict) or not data:
        return None
    cleaned = {}
    for key, value in data.items():
        if not str(key).isdigit():
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number < -12.0 or number > 12.0:
            return None
        cleaned[str(int(key))] = number
    return cleaned


def _clean_distances(data) -> dict | None:
    if not isinstance(data, dict) or not data:
        return None
    cleaned = {}
    for key, value in data.items():
        speaker_id = str(key)
        if not speaker_id.isdigit() or speaker_id not in DISTANCE_NAMES:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number < 0.0 or number > 60.0:
            return None
        cleaned[str(int(speaker_id))] = number
    return cleaned


def _read_presets() -> dict:
    empty = {"eq": {}, "levels": {}}
    if not PRESET_PATH.is_file():
        return empty
    try:
        data = json.loads(PRESET_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not isinstance(data, dict):
        return empty
    if "eq" not in data and "levels" not in data:
        return {"eq": data, "levels": {}}
    return {"eq": data.get("eq") or {}, "levels": data.get("levels") or {}}


def _write_presets(presets: dict) -> None:
    PRESET_PATH.parent.mkdir(parents=True, exist_ok=True)
    temporary = PRESET_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(presets, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(PRESET_PATH)


@app.route("/", methods=["GET"])
def index():
    return Response(PAGE_PATH.read_text(encoding="utf-8"), mimetype="text/html")

@app.route("/fader-cap.png", methods=["GET"])
def fader_cap():
    path = PAGE_PATH.with_name("fader-cap.png")
    return Response(path.read_bytes(), mimetype="image/png")

@app.route("/favicon.ico", methods=["GET"])
def favicon_ico():
    path = PAGE_PATH.with_name("favicon.ico")
    return Response(path.read_bytes(), mimetype="image/x-icon")

@app.route("/favicon.png", methods=["GET"])
def favicon_png():
    path = PAGE_PATH.with_name("favicon.png")
    return Response(path.read_bytes(), mimetype="image/png")


@app.route("/presets/<kind>", methods=["GET"])
def list_presets(kind):
    if kind not in {"eq", "levels"}:
        return jsonify({"error": "unknown preset kind"}), 404
    with _preset_lock:
        return jsonify({"presets": _read_presets()[kind]})


@app.route("/presets/<kind>/<path:name>", methods=["PUT"])
def save_preset(kind, name):
    if kind not in {"eq", "levels"}:
        return jsonify({"error": "unknown preset kind"}), 404
    cleaned_name = _clean_preset_name(name)
    payload = request.get_json(silent=True)
    cleaned = _clean_bands(payload) if kind == "eq" else _clean_levels(payload)
    if cleaned_name is None or cleaned is None:
        return jsonify({"error": "invalid preset"}), 400
    with _preset_lock:
        presets = _read_presets()
        presets[kind][cleaned_name] = cleaned
        _write_presets(presets)
    return jsonify({"ok": True, "name": cleaned_name})


@app.route("/presets/<kind>/<path:name>", methods=["DELETE"])
def delete_preset(kind, name):
    if kind not in {"eq", "levels"}:
        return jsonify({"error": "unknown preset kind"}), 404
    cleaned_name = _clean_preset_name(name)
    if cleaned_name is None:
        return jsonify({"error": "invalid name"}), 400
    with _preset_lock:
        presets = _read_presets()
        presets[kind].pop(cleaned_name, None)
        _write_presets(presets)
    return jsonify({"ok": True})

@app.route("/settings", methods=["GET"])
def get_settings():
    return jsonify({"host": RECV_HOST, "masterAsFader": MASTER_AS_FADER, "language": UI_LANGUAGE})

@app.route("/settings", methods=["POST"])
def post_settings():
    data = request.get_json(silent=True) or {}
    host = None
    if "host" in data:
        host = _clean_host(data.get("host"))
        if host is None:
            return jsonify({"error": "invalid host"}), 400
    master_as_fader = None
    if "masterAsFader" in data:
        if not isinstance(data.get("masterAsFader"), bool):
            return jsonify({"error": "invalid master fader setting"}), 400
        master_as_fader = data["masterAsFader"]
    language = None
    if "language" in data:
        language = _clean_language(data.get("language"))
        if language is None:
            return jsonify({"error": "invalid language"}), 400
    if host is None and master_as_fader is None and language is None:
        return jsonify({"error": "invalid settings"}), 400
    global MASTER_AS_FADER, UI_LANGUAGE
    with _settings_lock:
        if host is not None:
            _apply_host(host)
        if master_as_fader is not None:
            MASTER_AS_FADER = master_as_fader
        if language is not None:
            UI_LANGUAGE = language
        _save_settings()
    return jsonify({"ok": True, "host": RECV_HOST, "masterAsFader": MASTER_AS_FADER, "language": UI_LANGUAGE})

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"ok": True, "receiver": f"{RECV_HOST}:{RECV_PORT}"})

if __name__ == "__main__":
    if not RECV_HOST:
        raise SystemExit("DENON_HOST is empty. Set the receiver address in /etc/denon-eq.env or on the settings page.")
    print(f"Bridge läuft auf http://{LISTEN_HOST}:{LISTEN_PORT} — Receiver https://{RECV_HOST}:{RECV_PORT}")
    app.run(host=LISTEN_HOST, port=LISTEN_PORT, threaded=True)
