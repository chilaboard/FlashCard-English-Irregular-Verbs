"""
Build Script for Irregular Verbs Flashcards Web App
Scans data/ for arbitrary JSON files, auto-detects their schema,
reads logo from logo/, merges config, and injects into template.html.
Outputs to dist/index.html AND ./index.html.
"""

import base64
import html as html_lib
import json
import os
import re
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOGO_DIR = BASE_DIR / "logo"
TEMPLATE_PATH = BASE_DIR / "template.html"
CONFIG_PATH = BASE_DIR / "config.json"
DIST_DIR = BASE_DIR / "dist"
DIST_OUTPUT_PATH = DIST_DIR / "index.html"
ROOT_OUTPUT_PATH = BASE_DIR / "index.html"


def load_json_file(file_path: Path):
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[!] Error reading {file_path.name}: {e}")
        return None


LEVELS = ("easy", "medium", "hard")
_LEVEL_ALIASES = {
    "easy": ("easy", "1", "آسان"),
    "medium": ("medium", "2", "متوسط"),
    "hard": ("hard", "3", "سخت", "دشوار"),
}
CARD_KEYS = {"base", "past", "pp", "fa", "front", "back", "term", "translation", "primary", "items", "card_id", "cols"}
QUIZ_KEYS = {"question", "options", "answer", "type"}


def normalize_level(value):
    """Map the question's own `level` value to easy|medium|hard; None when missing or unrecognised."""
    if value is None:
        return None
    v = str(value).strip().lower()
    for lvl, words in _LEVEL_ALIASES.items():
        if v in words:
            return lvl
    return None


def normalize_question(q, default_level=None):
    """Return (clean_question, None) or (None, reason). Never guesses a level:
    `level` must be present in the question (default_level is only used for the
    explicit {"easy": [...]} structured format)."""
    if not isinstance(q, dict):
        return None, "item is not an object"
    text = q.get("question")
    if not isinstance(text, str) or not text.strip():
        return None, "empty 'question' text"
    raw_level = q.get("level")
    if raw_level in (None, ""):
        lvl = default_level
        if lvl is None:
            return None, "missing 'level' (must be easy, medium or hard)"
    else:
        lvl = normalize_level(raw_level)
        if lvl is None:
            return None, f"unrecognised level {raw_level!r} (use easy, medium or hard)"
    accepted = [str(a).strip() for a in q.get("accepted_answers", []) if str(a).strip()] if isinstance(q.get("accepted_answers"), list) else []
    answer = q.get("answer")
    answer = str(answer).strip() if answer is not None else ""
    if not answer and accepted:
        answer = accepted[0]
    if not answer:
        return None, "missing 'answer'"
    raw_opts = q.get("options")
    options = [str(o).strip() for o in raw_opts if str(o).strip()] if isinstance(raw_opts, list) else []
    qtype = str(q.get("type") or "").strip().lower()
    if options:
        if len(options) < 2:
            return None, "multiple choice needs at least 2 options"
        if answer not in options and not any(a in options for a in accepted):
            return None, "'answer' is not one of the options (must match exactly)"
        qtype = "multiple_choice"
    else:
        if qtype in ("multiple_choice", "mcq", "choice"):
            return None, "type is multiple_choice but 'options' is empty"
        qtype = "fill_in"
    return {
        "source_id": q.get("id", q.get("quiz_id")),
        "level": lvl,
        "type": qtype,
        "question": text.strip(),
        "options": options,
        "answer": answer,
        "accepted_answers": accepted,
        "explanation": str(q.get("explanation") or "").strip(),
    }, None


def add_questions(collected, questions, source, default_level=None):
    """Sort valid questions into their level; every skipped question is reported with its position."""
    added = {lvl: 0 for lvl in LEVELS}
    problems = []
    for pos, q in enumerate(questions, 1):
        clean, reason = normalize_question(q, default_level)
        if clean is None:
            sid = (q.get("id", q.get("quiz_id")) if isinstance(q, dict) else None)
            problems.append(f"#{pos}" + (f" (id={sid})" if sid is not None else "") + f": {reason}")
            continue
        collected["quiz"][clean["level"]].append(clean)
        added[clean["level"]] += 1
    summary = ", ".join(f"{added[l]} {l}" for l in LEVELS if added[l]) or "0 valid"
    print(f"  [+] {source}: quiz questions -> {summary}")
    if problems:
        print(f"  [WARN] {source}: skipped {len(problems)} invalid quiz question(s):")
        for line in problems[:10]:
            print(f"         - {line}")
        if len(problems) > 10:
            print(f"         ... and {len(problems) - 10} more")


def renumber_questions(collected):
    """Python owns question numbering: per-level counter, independent of ids used in the source files."""
    for lvl in LEVELS:
        for i, q in enumerate(collected["quiz"][lvl], 1):
            q["id"] = f"{lvl}_{i:03d}"


def item_kind(item):
    if not isinstance(item, dict):
        return "unknown"
    if any(k in item for k in CARD_KEYS):
        return "cards"
    if any(k in item for k in QUIZ_KEYS):
        return "quiz"
    return "unknown"


def detect_json_type(data):
    """Detect the role of JSON data based on its structure (every item of a list is inspected)."""
    if isinstance(data, list) and data:
        kinds = {item_kind(it) for it in data}
        if "cards" in kinds and "quiz" in kinds:
            return "mixed_list"
        if "cards" in kinds:
            return "cards"
        if "quiz" in kinds:
            return "quiz_list"

    if isinstance(data, dict):
        if "cards" in data or "deck_meta" in data:
            return "cards_dict"
        if isinstance(data.get("questions"), list):
            return "quiz_dict"
        if any(level in data for level in LEVELS):
            return "quiz_structured"
        if any(k in data for k in ("boxes", "intervals", "challenges")):
            return "leitner"
    return "unknown"


def collect_data(data_dir=None):
    if data_dir is None:
        data_dir = BASE_DIR / "data"
    elif isinstance(data_dir, str):
        data_dir = Path(data_dir)

    collected = {
        "cards": [],
        "deck_meta": {},
        "quiz": {"easy": [], "medium": [], "hard": []},
        "leitner": None,
        "custom_config": {},
        "file_configs": {},
        "phonetics_loaded": False,
        "phonetics_merged": 0,
        "skipped_files": [],
        "quiz_files": [],
    }

    if not data_dir.exists():
        print(f"Directory not found: {data_dir}")
        return collected

    json_files = sorted(data_dir.glob("*.json"), key=lambda p: p.name.lower())
    if not json_files:
        print("No JSON files found.")
        return collected

    print(f"Scanning {len(json_files)} JSON files in {data_dir.name}/ ...")

    def normalize_cards(raw_cards):
        """Keep the deck structure untouched (groups, columns, columns_lang, items).
        Flattening groups into fixed base/past/pp/fa fields lost the per-deck
        column metadata, so only ids are guaranteed here."""
        normalized = []
        for card in raw_cards:
            if not isinstance(card, dict):
                continue
            card = dict(card)
            if isinstance(card.get("items"), list):
                items = []
                for item in card["items"]:
                    if not isinstance(item, dict):
                        continue
                    item = dict(item)
                    item.setdefault("id", f"{card.get('card_id', 'g' + str(len(normalized) + 1))}_{len(items) + 1}")
                    items.append(item)
                card["items"] = items
            else:
                card.setdefault("id", card.get("card_id", str(len(normalized) + 1)))
            normalized.append(card)
        return normalized

    for file_path in json_files:
        if (file_path.name in ("phonetics.json", "cards_template.json", "cards_schema.json", "template.json", "schema.json")
                or file_path.name.endswith("_template.json") or file_path.name.endswith("_schema.json")):
            if file_path.name != "phonetics.json":  # phonetics.json is merged separately below
                collected["skipped_files"].append(file_path.name)
                print(f"  [*] Skipped template/schema file: {file_path.name}")
            continue
        data = load_json_file(file_path)
        if data is None:
            continue

        dtype = detect_json_type(data)
        if dtype == "cards_dict":
            if isinstance(data.get("deck_meta"), dict):
                collected["deck_meta"].update(data["deck_meta"])
            raw_cards = data.get("cards", [])
            if isinstance(raw_cards, list):
                normalized_cards = normalize_cards(raw_cards)
                collected["cards"].extend(normalized_cards)
                print(f"  [+] Loaded and normalized {len(normalized_cards)} cards from {file_path.name}")
            continue
        if dtype == "cards":
            normalized_cards = normalize_cards(data)
            collected["cards"].extend(normalized_cards)
            print(f"  [+] Loaded and normalized {len(normalized_cards)} cards from {file_path.name}")
        elif dtype == "mixed_list":
            cards_part = [it for it in data if item_kind(it) == "cards"]
            quiz_part = [it for it in data if item_kind(it) == "quiz"]
            print(f"  [WARN] {file_path.name}: mixes cards ({len(cards_part)}) and quiz questions ({len(quiz_part)}); each item goes to its own section. Keep them in separate files.")
            collected["cards"].extend(normalize_cards(cards_part))
            collected["quiz_files"].append(file_path.name)
            add_questions(collected, quiz_part, file_path.name)
        elif dtype == "quiz_structured":
            collected["quiz_files"].append(file_path.name)
            for lvl in LEVELS:
                if isinstance(data.get(lvl), list):
                    add_questions(collected, data[lvl], f"{file_path.name}[{lvl}]", default_level=lvl)
        elif dtype in ("quiz_list", "quiz_dict"):
            collected["quiz_files"].append(file_path.name)
            add_questions(collected, data if dtype == "quiz_list" else data["questions"], file_path.name)
        elif dtype == "leitner":
            if collected["leitner"] is not None:
                print(f"[WARN] Multiple Leitner files detected. Merging challenges and settings from {file_path.name} into existing Leitner config.")
                existing_ch = collected["leitner"].setdefault("challenges", [])
                new_ch = data.get("challenges", [])
                seen_ch_ids = {c.get("id") or (c.get("card_id"), c.get("prompt")) for c in existing_ch if isinstance(c, dict)}
                for ch in new_ch:
                    if not isinstance(ch, dict):
                        continue
                    ch_key = ch.get("id") or (ch.get("card_id"), ch.get("prompt"))
                    if ch_key not in seen_ch_ids:
                        existing_ch.append(ch)
                        seen_ch_ids.add(ch_key)
                for k, v in data.items():
                    if k != "challenges":
                        collected["leitner"][k] = v
            else:
                collected["leitner"] = data
            print(f"  [+] Loaded Leitner config from {file_path.name}")
        elif isinstance(data, dict):
            collected["custom_config"].update(data)
            collected["file_configs"].update(data)
            print(f"  [*] Loaded config from {file_path.name}")

    phonetics_path = data_dir / "phonetics.json"
    if phonetics_path.exists():
        phonetics_data = load_json_file(phonetics_path)
        if phonetics_data is not None:
            collected["phonetics_loaded"] = True
            if isinstance(phonetics_data, dict) and isinstance(phonetics_data.get("phonetics"), dict):
                phonetics_data = phonetics_data["phonetics"]

            phonetics_lookup = {}
            if isinstance(phonetics_data, dict):
                entries = phonetics_data.items()
                for base, ph in entries:
                    key = str(base).strip().lower()
                    if key and isinstance(ph, dict):
                        phonetics_lookup[key] = ph
            elif isinstance(phonetics_data, list):
                for ph in phonetics_data:
                    if isinstance(ph, dict) and ph.get("base") is not None:
                        key = str(ph.get("base")).strip().lower()
                        if key:
                            phonetics_lookup[key] = ph

            def card_key(item):
                for k in ("base", "front"):
                    if item.get(k):
                        return str(item[k]).strip().lower()
                cols = item.get("cols")
                if isinstance(cols, list) and cols:
                    return str(cols[0]).strip().lower()
                return ""

            targets = []
            for card in collected["cards"]:
                targets.extend(card["items"] if isinstance(card.get("items"), list) else [card])
            matched_keys = set()
            for card in targets:
                base_key = card_key(card)
                if base_key not in phonetics_lookup:
                    continue
                matched_keys.add(base_key)
                ph = phonetics_lookup[base_key]
                updated = False
                if "ipa" in ph and ph["ipa"]:
                    card["ipa"] = ph["ipa"]
                    updated = True
                if "tts_override" in ph and ph["tts_override"] is not None:
                    card["tts_override"] = ph["tts_override"]
                    updated = True
                if "note" in ph and ph["note"]:
                    existing_note = card.get("note")
                    if existing_note and str(existing_note).strip():
                        if ph["note"] not in existing_note:
                            card["note"] = f"{existing_note} — {ph['note']}"
                    else:
                        card["note"] = ph["note"]
                    updated = True
                if updated:
                    collected["phonetics_merged"] += 1
            unmatched = sorted(set(phonetics_lookup) - matched_keys)
            if unmatched:
                print(f"  [WARN] phonetics.json: {len(unmatched)} entries matched no card (first column / base / front): {', '.join(unmatched[:8])}{' ...' if len(unmatched) > 8 else ''}")

    renumber_questions(collected)
    return collected


def get_logo_base64(logo_dir: Path = LOGO_DIR) -> str:
    """Reads first supported image in logo_dir and returns data URL."""
    if not logo_dir.exists():
        return ""

    supported = {
        ".webp": "image/webp",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".svg": "image/svg+xml",
        ".gif": "image/gif",
        ".ico": "image/x-icon",
    }

    for f in sorted(logo_dir.iterdir()):
        ext = f.suffix.lower()
        if ext in supported and f.is_file():
            b64 = base64.b64encode(f.read_bytes()).decode("ascii")
            mime = supported[ext]
            return f"data:{mime};base64,{b64}"

    return ""


def validate_output(html: str, collected: dict, app_id: str):
    """Hard errors that must stop the build; soft issues are only printed as warnings."""
    problems = []
    leftovers = sorted(set(re.findall(r"__[A-Z_]{3,}__", re.sub(r"/\*__[A-Z_]+__\*/", "", html))))
    if leftovers:
        problems.append(f"unreplaced tokens left in output: {', '.join(leftovers)}")
    if "/*__CARDS_DATA_PLACEHOLDER__*/" in html and not collected["cards"]:
        problems.append("no cards were loaded from data/")
    if "font/ttf;base64," not in html:
        problems.append("embedded Vazirmatn font (base64 @font-face) is missing from the template")

    ids = set()
    for g_idx, card in enumerate(collected["cards"], 1):
        items = card.get("items") if isinstance(card.get("items"), list) else [card]
        cols_meta = card.get("columns") or card.get("headers")
        langs_meta = card.get("columns_lang")
        title = card.get("title") or f"card #{g_idx}"
        if isinstance(cols_meta, list) and isinstance(langs_meta, list) and len(cols_meta) != len(langs_meta):
            print(f"[WARN] '{title}': columns ({len(cols_meta)}) and columns_lang ({len(langs_meta)}) lengths differ; missing languages are auto-detected")
        for it in items:
            if not isinstance(it, dict):
                continue
            iid = str(it.get("id", ""))
            if iid in ids:
                problems.append(f"duplicate card id: {iid}")
            ids.add(iid)
            cols = it.get("cols")
            if isinstance(cols, list) and isinstance(cols_meta, list) and len(cols) != len(cols_meta):
                print(f"[WARN] '{title}' item {iid}: {len(cols)} values but {len(cols_meta)} columns")
    return problems


def build():
    if not TEMPLATE_PATH.exists():
        print(f"[!] Critical Error: Template file '{TEMPLATE_PATH.name}' not found!")
        sys.exit(1)

    app_config = {}
    if CONFIG_PATH.exists():
        app_config = load_json_file(CONFIG_PATH) or {}

    collected = collect_data()
    if collected["phonetics_loaded"]:
        print(f"    - Phonetics merged into {collected['phonetics_merged']} cards")

    if collected["file_configs"]:
        merged_config = dict(collected["file_configs"])
        merged_config.update(app_config)
        app_config = merged_config

    app_id = str(app_config.get("app_id") or "").strip()
    if not app_id:
        print("[!] Critical Error: 'app_id' is missing in config.json (it isolates this app's local storage).")
        sys.exit(1)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", app_id):
        print(f"[!] Critical Error: invalid app_id {app_id!r}: use only letters, digits, '_' or '-' (max 64 chars).")
        sys.exit(1)

    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        html = f.read()

    logo_data_url = get_logo_base64()

    # پشتیبانی از هر دو حالت: کلیدها در ریشه یا داخل شیء "app"
    cfg = app_config.get("app", {}) if isinstance(app_config.get("app"), dict) else app_config

    replacements = {
        "__APP_TITLE__": (
            cfg.get("title") or app_config.get("title") or collected["deck_meta"].get("title") or "Irregular Verbs Flashcards"
        ),
        "__APP_SUBTITLE__": (
            cfg.get("subtitle") or app_config.get("subtitle") or "Learn & Master English Irregular Verbs"
        ),
        "__APP_BRAND__": (
            cfg.get("brand_name")
            or cfg.get("brand")
            or cfg.get("app_brand")
            or cfg.get("name")
            or app_config.get("brand_name")
            or app_config.get("brand")
            or "ChilaBoard"
        ),
        "__APP_BRAND_URL__": (
            cfg.get("brand_url")
            or cfg.get("brand_link")
            or cfg.get("url")
            or cfg.get("link")
            or app_config.get("brand_url")
            or "#"
        ),
        "__APP_LOGO_DATA_URL__": logo_data_url,
    }


    for token, val in replacements.items():
        if token == "__APP_LOGO_DATA_URL__":
            html = html.replace(token, str(val))
        else:
            html = html.replace(token, html_lib.escape(str(val).strip(), quote=True))

    def js_json(obj):
        """JSON that is safe inside an inline <script> block."""
        return (json.dumps(obj, ensure_ascii=False, indent=2)
                .replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))

    cards_json = js_json({"deck_meta": collected["deck_meta"], "cards": collected["cards"]})
    has_quiz = any(len(v) > 0 for v in collected["quiz"].values())
    quiz_json = js_json(collected["quiz"]) if has_quiz else "null"
    config_json = js_json(app_config)
    leitner_json = js_json(collected["leitner"]) if collected.get("leitner") else "null"

    placeholder_warnings = []
    injection_patterns = [
        ("CARDS", r"/\*__CARDS_DATA_PLACEHOLDER__\*/\s*(\[.*?\]|\{.*?\})", cards_json),
        ("QUIZ", r"/\*__QUIZ_DATA_PLACEHOLDER__\*/\s*(null|\[.*?\]|\{.*?\})", quiz_json),
        ("CONFIG", r"/\*__CONFIG_DATA_PLACEHOLDER__\*/\s*\{.*?\}", config_json),
        ("LEITNER", r"/\*__LEITNER_DATA_PLACEHOLDER__\*/\s*(null|\[.*?\]|\{.*?\})", leitner_json),
    ]
    for label, pattern, replacement in injection_patterns:
        marker = f"/*__{label}_DATA_PLACEHOLDER__*/"
        start = html.find(marker)
        if start < 0:
            warning = f"[WARN] Placeholder '__{label}_DATA_PLACEHOLDER__' not found in template!"
            print(warning)
            placeholder_warnings.append(label)
            continue
        end = start + len(marker)
        # Consume following whitespace/comments and an existing JSON value, if present.
        pos = end
        while True:
            while pos < len(html) and html[pos].isspace():
                pos += 1
            if html.startswith('/*', pos):
                close = html.find('*/', pos + 2)
                if close >= 0:
                    pos = close + 2
                    continue
            if html.startswith('//', pos):
                nl = html.find('\n', pos + 2)
                pos = len(html) if nl < 0 else nl + 1
                continue
            break
        if pos < len(html) and html[pos] in '{["-0123456789tfn':
            try:
                _, consumed = json.JSONDecoder().raw_decode(html[pos:])
                end = pos + consumed
            except json.JSONDecodeError:
                pass
        html = html[:start] + replacement + html[end:]

    problems = validate_output(html, collected, app_id)
    if problems:
        print("\n[!] Build validation failed:")
        for p in problems:
            print(f"    - {p}")
        sys.exit(1)

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    with open(DIST_OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    with open(ROOT_OUTPUT_PATH, "w", encoding="utf-8") as f:
        f.write(html)

    easy_cnt = len(collected["quiz"]["easy"])
    med_cnt = len(collected["quiz"]["medium"])
    hard_cnt = len(collected["quiz"]["hard"])
    total_quiz = easy_cnt + med_cnt + hard_cnt

    leitner = collected.get("leitner")
    challenges = leitner.get("challenges", []) if isinstance(leitner, dict) else []
    card_ids_set = set()
    for c in collected["cards"]:
        if not isinstance(c, dict):
            continue
        for it in (c.get("items") if isinstance(c.get("items"), list) else [c]):
            if isinstance(it, dict):
                card_ids_set.add(str(it.get("id", it.get("card_id", ""))))
    valid_matches = sum(1 for ch in challenges if str(ch.get("card_id", "")) in card_ids_set)
    missing_ids = [str(ch.get("card_id", "")) for ch in challenges if str(ch.get("card_id", "")) not in card_ids_set]
    quiz_cfg = app_config.get("quiz_settings", {}) if isinstance(app_config.get("quiz_settings"), dict) else {}
    if collected["quiz_files"] and not has_quiz:
        print(f"[WARN] Quiz files were found ({', '.join(collected['quiz_files'])}) but contain no valid questions: the Quiz tab will not be created.")
    if has_quiz:
        for lvl in LEVELS:
            have = len(collected["quiz"][lvl])
            want = (quiz_cfg.get(lvl) or {}).get("question_count")
            if have == 0:
                print(f"[WARN] Quiz level '{lvl}' has no questions: the app will show it as unavailable.")
            elif isinstance(want, int) and have < want:
                print(f"[WARN] Quiz level '{lvl}' has {have} questions but quiz_settings asks for {want}; all {have} will be used.")
    penalty = quiz_cfg.get("wrong_penalty", 1)
    if isinstance(penalty, bool) or not isinstance(penalty, (int, float)) or penalty < 0:
        print(f"[WARN] quiz_settings.wrong_penalty={penalty!r} is not a number >= 0; the default 1 will be used.")
        penalty = 1
    print("\n[+] Build completed successfully:")
    print(f"    - app_id: {app_id}  (storage key: fc_{app_id}_data)")
    print(f"    - Dist output: {DIST_OUTPUT_PATH.relative_to(BASE_DIR)}")
    print(f"    - Root output: {ROOT_OUTPUT_PATH.relative_to(BASE_DIR)}")
    print("\nExecution Summary:")
    print(f"    - Groups: {len(collected['cards'])}; Total Cards: {len(card_ids_set)}")
    print(f"    - Quiz: {total_quiz} questions (Easy: {easy_cnt}, Medium: {med_cnt}, Hard: {hard_cnt})")
    if has_quiz:
        print(f"    - Quiz scoring: wrong-answer penalty = {penalty} (score = (correct - wrong x penalty) / total x 100, min 0)")
    print(f"    - Leitner: {'Present' if leitner else 'Absent'}; Challenges: {len(challenges)}; Card ID matches: {valid_matches}/{len(challenges)}" + (f"; missing IDs: {', '.join(missing_ids)}" if missing_ids else ""))
    for label, _, _ in injection_patterns:
        print(f"    - Placeholder {label}: {'WARN (not found)' if label in placeholder_warnings else 'OK'}")
    print(f"    - Skipped files: {', '.join(collected['skipped_files']) if collected['skipped_files'] else 'None'}")
    print(f"    - Placeholder warnings: {len(placeholder_warnings)}")


if __name__ == "__main__":
    build()
