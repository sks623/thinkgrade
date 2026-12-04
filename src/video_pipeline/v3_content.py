"""Locked quiz ordering, grounded bullets and model-authored scene recipes."""

from collections import Counter
from decimal import Decimal
import hashlib
import json
import math
import random
import re

from .content import Blocked, load, normalize
from .providers import DeepSeek, log, zai_scene
from .teaching import GROUPS, valid_speech

LETTERS = "ABCD"
THEMES = ("probe", "poultry", "hand", "institution", "economy", "landscape", "device", "abstract")
GEOMETRY = ("box", "sphere", "capsule", "cone", "cylinder", "torus", "ico")
DEFAULT_SCENE_MODELS = ("deepseek",)
MODELS = {"deepseek": "deepseek-flash", "hydrogen": "gemini-4-hydrogen", "neon": "gemini-4-neon",
          "glm": "glm-5.3"}

BULLET_PROMPT = """You are editing the English on-screen bullets for an Odia exam lesson.
Use only the locked quiz and digest facts below. Include every p fact, news first,
followed by up to three relevant b/s facts. Each bullet teaches one idea and is
an exact excerpt (prefer a full clause, preserve qualifiers) of its cited fact.
Return JSON only: {"theme":"probe", "bullets":[{"id":"line1","fact_id":"p1","text":"exact excerpt"}]}.
Use 12-164 characters per bullet. If one fact is long, pick its central clause,
so the subsequent spoken explanation can cover the rest. Do not add facts.
Theme must be one of: probe, poultry, hand, institution, economy, landscape, device, abstract.
Pick an object relevant to the headline, not a decorative chart or an answer graphic."""

SCRIPT_PROMPT = """You are a friendly Odia teacher. Write in conversational Odia script,
using English names and exam terms where natural. Stick to supplied facts and qualifiers.
Return only JSON {"items":[{"question_id":"...", "brief":"...", "paraphrase":"...",
"think":"...", "teaching":[{"id":"line1","speech":"..."}]}]}. Brief and paraphrase are
distinct short sentences: brief is a varied Odia transition leading into this question
(no greeting words if mid-episode), and paraphrase is one concise topic gist (maximum 100
characters), not a translation or second reading of the full question. Think is a fresh,
varied short Odia prompt (<85 characters) encouraging the learner to pick an option without
stating any number, second, or countdown duration. The exact English question is read once,
word-for-word, by code. Do not read options or reveal the answer.
Write exactly one spoken block per supplied bullet, in the supplied order. Explain
the whole fact naturally, including details beyond the displayed excerpt. Keep
blocks under 280 characters, no directions, claims beyond the sources, or markup."""

INTRO_PROMPT = """Write a fresh, warm daily opening and closing script for a SwayamPrep
Daily Current Affairs MCQ lesson in natural conversational Odia script (with English exam
or topic names in Latin script where natural). Use ONLY the supplied edition date, question
count, and headline/category highlights. Return strictly JSON:
{"intro":[{"label":"...", "speech":"..."}], "outro":"..."}
Provide EXACTLY 7 distinct short intro beats matching these 7 stages in order:
1) Greeting with today's edition date
2) Aspirant study check-in
3) What today's edition covers (mention top themes / Odisha highlight if present)
4) Challenge to attempt all MCQs honestly using the 5-second timer
5) Quick reminder to like & share the session
6) Daily digest PDF note (available on Telegram / description)
7) Energetic lead-in to Question 1
Each speech must be 12-165 characters in Odia script. Also return 1 fresh closing outro line
(15-155 characters in Odia script)."""

SCENE_PROMPT = """Design one original Three.js background animation per question in this
batch. It plays ONLY behind English teaching bullets. Look like a restrained
documentary title sequence: cinematic object silhouette, quiet depth, asymmetric
framing on the RIGHT, no text, no icons, no people or labels. Construct the relevant
object using geometry, not random shapes. Leave the LEFT quiet for subtitles.

Write scene-building JavaScript calls using EXACTLY this subset (one per line):
scene.add({"type":"sphere","at":[0,0,0],"scale":[1.3,0.9,1],"rotate":[0,0,0],"tone":"silver","motion":"still"});
Use 4-24 calls for a distinct composition. type: box, sphere, capsule, cone,
cylinder, torus, ico. at: coordinates in [-5,5]. scale: dimensions [.04,5].
rotate: radians in [-6.3,6.3]. tone: bronze, silver, teal, steel, ink.
motion: still, drift, spin or orbit. No variables, loops, imports, expressions,
comments or other functions. The host supplies lights, camera, materials and timeline.
Return JSON {"scenes":[{"question_id":"...","code":"scene.add(...);\n..."}]}."""


def balance_options(quiz, edition):
    rng = random.Random(f"{edition}:v3")
    order = list(LETTERS)
    rng.shuffle(order)
    remaining = Counter(order[i % 4] for i in range(len(quiz)))
    output, previous = [], ""
    for row in quiz:
        letter = max((x for x in order if remaining[x]), key=lambda x: (x != previous, remaining[x], rng.random()))
        remaining[letter] -= 1
        previous = letter
        distractors = [row["options"][key] for key in LETTERS if key != row["correct_option"]]
        rng.shuffle(distractors)
        options = {key: row["options"][row["correct_option"]] if key == letter else distractors.pop() for key in LETTERS}
        output.append(row | {"options": options, "correct_option": letter})
    return output


def validate_bullets(raw, facts):
    if not isinstance(raw, dict) or raw.get("theme") not in THEMES or not isinstance(raw.get("bullets"), list):
        raise ValueError("Missing theme or bullet list")
    prepared, covered, previous = [], set(), -1
    for row in raw["bullets"]:
        if not isinstance(row, dict):
            raise ValueError("Malformed bullet")
        key, line = row.get("fact_id"), row.get("text")
        if (not isinstance(key, str) or key not in facts or key in covered
                or not isinstance(line, str) or not 12 <= len(line.strip()) <= 164
                or not normalize(line) or line.strip().casefold() not in facts[key].casefold()
                or "\n" in line):
            raise ValueError("Each bullet must excerpt a distinct supplied fact")
        rank = "pbs".index(key[0])
        if rank < previous:
            raise ValueError("Current news must come before background and static GK")
        previous = rank
        covered.add(key)
        prepared.append({"id": f"line{len(prepared)+1}", "fact_id": key, "text": line.strip(), "group": GROUPS[key[0]]})
    if not prepared or set(k for k in facts if k.startswith("p")) - covered or sum(k[0] != "p" for k in covered) > 3:
        raise ValueError("News coverage is incomplete or too many optional facts were included")
    return {"theme": raw["theme"], "bullets": prepared}


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def bullets_for(directory, store, google, items):
    results = {}
    for item in items:
        key = item["question_id"]
        payload = {k: item[k] for k in ("question_id", "headline", "question_en", "answer_en", "facts")}
        cache = directory / f"bullets-{fingerprint([BULLET_PROMPT, MODELS['hydrogen'], payload])}.json"
        if store.restore(cache):
            results[key] = validate_bullets(load(cache), item["facts"])
            continue
        feedback = ""
        for attempt in range(1, 3):
            log("teaching_bullets", question_id=key, attempt=attempt)
            raw = google.narrate(BULLET_PROMPT, payload | {"repair": feedback}, thinking="LOW",
                                 stage="teaching_bullets", max_tokens=4200)
            try:
                results[key] = validate_bullets(raw, item["facts"])
            except ValueError as exc:
                feedback = str(exc)
            else:
                store.save_json(cache, results[key])
                break
        else:
            raise Blocked(f"Bullet review needed for {key}: {feedback}")
    store.save_json(directory / "bullet_bundle.json", results)
    return results


def validate_script(raw, item, bullets):
    if not isinstance(raw, dict) or raw.get("question_id") != item["question_id"]:
        raise ValueError("Missing script for this question")
    for role in ("brief", "paraphrase"):
        cue = raw.get(role)
        if not valid_speech(cue, 200 if role == "brief" else 100):
            raise ValueError(f"Invalid {role}")
        if any(f" {normalize(option)} " in f" {normalize(cue)} "
               for option in item["options"].values() if len(normalize(option)) > 2):
            raise ValueError(f"Option leaked into {role}")
    if normalize(raw["brief"]) == normalize(raw["paraphrase"]):
        raise ValueError("Repeated question brief")
    think_cue = raw.get("think")
    if think_cue is not None:
        if not valid_speech(think_cue, 100):
            raise ValueError("Invalid think")
        if re.search(r"\d|\b(seconds?|minutes?)\b|ସେକେଣ୍ଡ|ମିନିଟ", normalize(think_cue)):
            raise ValueError("Think cue must not announce a duration")
        if any(f" {normalize(option)} " in f" {normalize(think_cue)} "
               for option in item["options"].values() if len(normalize(option)) > 2):
            raise ValueError("Option leaked into think")
    teaching = raw.get("teaching")
    if not isinstance(teaching, list) or len(teaching) != len(bullets):
        raise ValueError("Missing or extra teaching beats")
    seen = set()
    for beat, bullet in zip(teaching, bullets):
        if (not isinstance(beat, dict) or beat.get("id") != bullet["id"] or not valid_speech(beat.get("speech"), 280)):
            raise ValueError("Teaching beat does not match its English bullet")
        speech = normalize(beat["speech"])
        if speech in seen:
            raise ValueError("Repeated teaching beat")
        nums = lambda text: set(re.findall(r"\d+", text.translate(str.maketrans(
            "\u0b66\u0b67\u0b68\u0b69\u0b6a\u0b6b\u0b6c\u0b6d\u0b6e\u0b6f", "0123456789")).replace(",", "")))
        allowed = " ".join((item["facts"][bullet["fact_id"]], item["headline"], item["answer_en"], item["question_en"]))
        allowed_numbers = nums(allowed)
        # Script can speak "nine" as 9; this is a formatting change, not a new claim.
        for index, word in enumerate(("zero", "one", "two", "three", "four", "five", "six", "seven", "eight",
                                      "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
                                      "sixteen", "seventeen", "eighteen", "nineteen", "twenty")):
            if re.search(rf"\b{word}\b", allowed, re.I):
                allowed_numbers.add(str(index))
        for index, word in enumerate(("first", "second", "third", "fourth", "fifth", "sixth", "seventh",
                                      "eighth", "ninth", "tenth", "eleventh", "twelfth", "thirteenth",
                                      "fourteenth", "fifteenth", "sixteenth", "seventeenth", "eighteenth",
                                      "nineteenth", "twentieth"), 1):
            if re.search(rf"\b{word}\b", allowed, re.I):
                allowed_numbers.add(str(index))
        if unknown := nums(beat["speech"]) - allowed_numbers:
            raise ValueError(f"{bullet['id']} introduced digits {', '.join(sorted(unknown))}; use the supplied digits")
        seen.add(speech)
    keys = ["question_id", "brief", "paraphrase"] + (["think"] if think_cue is not None else []) + ["teaching"]
    return {k: raw[k] for k in keys}


def validate_daily_intro(raw):
    if not isinstance(raw, dict):
        raise ValueError("Daily intro must be a JSON object")
    rows = raw.get("intro")
    outro = raw.get("outro")
    if not isinstance(rows, list) or len(rows) != 7:
        raise ValueError("Daily intro must contain exactly 7 intro beats")
    cleaned, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Malformed intro beat")
        label = str(row.get("label") or "").strip()
        speech = str(row.get("speech") or "").strip()
        if not label or not valid_speech(speech, 175):
            raise ValueError("Invalid Odia intro beat")
        norm = normalize(speech)
        if norm in seen:
            raise ValueError("Duplicate Odia intro beat")
        seen.add(norm)
        cleaned.append({"label": label, "speech": speech})
    if not isinstance(outro, str) or not valid_speech(outro.strip(), 160):
        raise ValueError("Invalid Odia outro line")
    return {"intro": cleaned, "outro": outro.strip()}


def scripts_for(directory, store, google, items, approved):
    results = {}
    for offset in range(0, len(items), 5):
        batch = items[offset:offset+5]
        paths, payload, pending = {}, {}, {}
        for item in batch:
            key = item["question_id"]
            bullets = approved[key]["bullets"]
            payload[key] = {k: item[k] for k in ("question_id", "question_en", "options", "correct_option", "answer_en")}
            payload[key].update(bullets=bullets, facts={b["fact_id"]: item["facts"][b["fact_id"]] for b in bullets})
            path = directory / f"script-{fingerprint([SCRIPT_PROMPT, MODELS['hydrogen'], payload[key]])}.json"
            paths[key] = path
            if store.restore(path):
                results[key] = validate_script(load(path), item, bullets)
            else:
                pending[key] = item
        errors = {}
        for attempt in range(1, 3):
            if not pending:
                break
            log("v3_script_batch", items=len(pending), attempt=attempt)
            response = google.narrate(SCRIPT_PROMPT, {"items": [payload[q] for q in pending],
                                                    "repair": errors}, thinking="LOW")
            rows = response.get("items")
            by_id = {row["question_id"]: row for row in rows if isinstance(row, dict) and
                     isinstance(row.get("question_id"), str)} if isinstance(rows, list) else {}
            errors = {}
            for key, item in list(pending.items()):
                try:
                    results[key] = validate_script(by_id.get(key), item, approved[key]["bullets"])
                except ValueError as exc:
                    errors[key] = str(exc)
                else:
                    store.save_json(paths[key], results[key])
                    del pending[key]
        if pending:
            raise Blocked(f"Script review needed: {errors}")
    store.save_json(directory / "teaching_scripts.json", results)
    return results


def parse_scene(code):
    """Interpret only literal scene.add objects. Model-authored JS is never executed."""
    if not isinstance(code, str) or len(code) > 8000:
        raise ValueError("Scene code missing or oversized")
    lines = code.strip().splitlines()
    if not 4 <= len(lines) <= 24:
        raise ValueError("Use 4 to 24 scene.add calls")
    result = []
    for line in lines:
        if not (match := re.fullmatch(r"\s*scene\.add\((\{.*\})\);\s*", line)):
            raise ValueError("Unsupported scene instruction")
        mesh = json.loads(match[1])
        if set(mesh) != {"type", "at", "scale", "rotate", "tone", "motion"} or (
                mesh["type"] not in GEOMETRY or mesh["tone"] not in ("bronze", "silver", "teal", "steel", "ink")
                or mesh["motion"] not in ("still", "drift", "spin", "orbit")):
            raise ValueError("Unsupported scene object")
        for axis, low, high in (("at", -5, 5), ("scale", .04, 5), ("rotate", -6.3, 6.3)):
            values = mesh[axis]
            if not isinstance(values, list) or len(values) != 3 or any(
                    type(x) not in (float, int) or not math.isfinite(x) or not low <= x <= high for x in values):
                raise ValueError("Object coordinates outside safe scene limits")
        result.append(mesh)
    return result


def model_scenes(directory, store, google, usage, items, approved, provider, *, allow_paid_neon):
    model = MODELS[provider]
    payload = [{"question_id": q["question_id"], "headline": q["headline"],
                "theme": approved[q["question_id"]]["theme"]} for q in items]
    compiled, source = {}, {}
    for offset in range(0, len(payload), 5):
        batch = payload[offset:offset+5]
        pending = {row["question_id"]: row for row in batch}
        errors = {}
        for attempt in range(1, 3):
            if not pending:
                break
            for key in list(pending):
                path = directory / f"scene-{provider}-{fingerprint([SCENE_PROMPT, model, pending[key]])}.json"
                if store.restore(path):
                    source[key] = load(path)["code"]
                    compiled[key] = parse_scene(source[key])
                    del pending[key]
            if not pending:
                break
            if provider == "neon" and not allow_paid_neon:
                raise Blocked("Gemini 4 Neon requires paid-tier access; use --allow-paid-neon to opt in")
            data = {"items": list(pending.values()), "repair": errors}
            log("scene_generation", model=model, questions=len(pending), attempt=attempt)
            if provider == "deepseek":
                client = DeepSeek(usage)
                client.credit(Decimal("0.01"))
                response = client.json(SCENE_PROMPT, data, stage="scene_deepseek", max_tokens=6500)
            elif provider == "glm":
                response = zai_scene(SCENE_PROMPT, data, model=model, usage=usage)
            else:
                response = google.narrate(SCENE_PROMPT, data, model=model, stage=f"scene_{provider}",
                                          thinking="LOW", max_tokens=6500)
            rows = response.get("scenes")
            by_id = {row["question_id"]: row.get("code") for row in rows if isinstance(row, dict) and
                     isinstance(row.get("question_id"), str)} if isinstance(rows, list) else {}
            for key in list(pending):
                try:
                    compiled[key] = parse_scene(by_id.get(key))
                except ValueError as exc:
                    errors[key] = str(exc)
                else:
                    source[key] = by_id[key]
                    path = directory / f"scene-{provider}-{fingerprint([SCENE_PROMPT, model, pending[key]])}.json"
                    store.save_json(path, {"code": source[key]})
                    del pending[key]
        if pending:
            raise Blocked(f"{provider} scene needs repair: {errors}")
    store.save_json(directory / f"scene_source_{provider}.json", {"model": model, "source": source})
    return compiled
