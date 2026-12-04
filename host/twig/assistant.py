"""The Exchange assistant: a voice-first, multilingual (English, Hindi, Tamil)
front door to TWIG Exchange.

It is a deterministic dialogue manager, not a chatbot and not an agent:

- Intents are recognised from a small keyword lexicon per language (the same
  approach as workflow.LEX), so behaviour is predictable and testable offline.
- Read-only intents (search, explain, compare, compatibility, help) answer at once.
- Consequential intents (share, publish, import, reproduce) only create a
  *pending action* with a preview. Nothing happens until the same signed-in
  person confirms it (a button, or saying "yes"/"हाँ"/"ஆம்"). Pending actions
  are stored server-side, bound to that person, single-use, and expire.
- Confirming a reproduction only creates a `reproduce` workflow run. Its
  `target.start` step still waits for a human approval in the approvals queue,
  and twigd's admission control and guardrail still decide on the target. The
  assistant cannot approve, set flags, clear latches, deploy or grant anything.
- Publishing needs an explicit visibility. "Unlisted" is never called private.

Speech recognition and synthesis stay in the browser (web/app.js, the single
existing voice stack). Audio never reaches this module, only the final text.
"""
from __future__ import annotations

import re
import secrets
import time

from . import capsule as C
from .exchange import ExchangeError
from .store import dumps

PENDING_TTL_S = 180
LANGS = ("en", "hi", "ta")

# Order matters: the first intent whose words appear wins. Confirm and cancel are
# only considered for short utterances, so "why did the guardrail stop it" is an
# explanation request, not a cancellation.
LEX = {
    "cancel":    {"en": ["cancel", "never mind", "nevermind", "abort", "don't", "do not", "no", "stop"],
                  "hi": ["रद्द", "नहीं", "मत", "रुको", "कैंसल"],
                  "ta": ["ரத்து", "வேண்டாம்", "இல்லை", "நிறுத்து"]},
    "confirm":   {"en": ["yes", "confirm", "go ahead", "do it", "proceed", "ok", "okay", "sure"],
                  "hi": ["हाँ", "हां", "ठीक है", "पुष्टि", "जी हाँ"],
                  "ta": ["ஆம்", "சரி", "உறுதி"]},
    "help":      {"en": ["help", "what can you do"],
                  "hi": ["मदद", "सहायता"],
                  "ta": ["உதவி"]},
    "publish":   {"en": ["publish", "post it", "make a link", "share link", "get a link", "upload"],
                  "hi": ["प्रकाशित", "लिंक"],
                  "ta": ["வெளியிடு", "இணைப்பு"]},
    "share":     {"en": ["share", "package", "send", "export", "capsule of"],
                  "hi": ["शेयर", "साझा", "भेज"],
                  "ta": ["பகிர்", "அனுப்பு", "ஷேர்"]},
    "import":    {"en": ["import", "receive", "load", "open the link", "bring in", "gist.github.com"],
                  "hi": ["आयात", "इम्पोर्ट", "लाओ"],
                  "ta": ["இறக்குமதி", "கொண்டு வா"]},
    "compat":    {"en": ["compatible", "can i run", "will it run", "can i reproduce", "work here", "compatibility",
                         "what is missing", "missing"],
                  "hi": ["संगत", "चल सकता", "चलेगा"],
                  "ta": ["பொருந்து", "இயங்குமா", "ஓடுமா"]},
    "reproduce": {"en": ["reproduce", "rerun", "re-run", "replicate", "run it here", "run it locally", "try it here"],
                  "hi": ["दोहरा", "दोबारा चला", "फिर से चला"],
                  "ta": ["மீண்டும் இயக்கு", "மறுபடி", "மறு உருவாக்க"]},
    "compare":   {"en": ["compare", "versus", " vs ", "difference", "differ"],
                  "hi": ["तुलना", "फर्क", "अंतर"],
                  "ta": ["ஒப்பிடு", "ஒப்பீடு", "வித்தியாசம்"]},
    "explain":   {"en": ["explain", "why", "what happened", "summar", "tell me about", "describe"],
                  "hi": ["समझा", "क्यों", "बताओ", "बताइए"],
                  "ta": ["விளக்கு", "ஏன்", "சொல்லு"]},
    "search":    {"en": ["find", "search", "show", "list", "look for", "any ", "which"],
                  "hi": ["खोज", "ढूंढ", "दिखा"],
                  "ta": ["தேடு", "காட்டு", "பட்டியல்"]},
}
ORDER = ["help", "import", "publish", "share", "compat", "reproduce", "compare", "explain", "search"]

VIS_WORDS = {"public": ["public", "सार्वजनिक", "பொது"],
             "unlisted": ["unlisted", "secret", "link only", "link-only", "private", "गुप्त", "अनलिस्टेड", "மறைவான"]}

# Localised replies. Technical identifiers (capsule ids, verdicts, flag names)
# stay as they are: engineers search for them verbatim.
T = {
    "help": {
        "en": "I can share an experiment, publish a capsule as a link, import a capsule, search, explain, compare, "
              "check compatibility, and start a guarded reproduction. Anything that changes something waits for "
              "your yes.",
        "hi": "मैं प्रयोग साझा कर सकता हूँ, कैप्सूल का लिंक बना सकता हूँ, कैप्सूल आयात, खोज, समझाना, तुलना, संगतता जाँच और "
              "सुरक्षित पुनरुत्पादन शुरू कर सकता हूँ। कोई भी बदलाव आपकी 'हाँ' के बाद ही होगा।",
        "ta": "நான் சோதனையைப் பகிர, இணைப்பாக வெளியிட, கேப்ஸ்யூலை இறக்குமதி செய்ய, தேட, விளக்க, ஒப்பிட, பொருத்தம் "
              "சரிபார்க்க, பாதுகாப்பாக மீண்டும் இயக்கத் தொடங்க உதவுவேன். எந்த மாற்றமும் உங்கள் 'ஆம்' பிறகே நடக்கும்.",
    },
    "unknown": {
        "en": "I did not catch an action. Try: share my last experiment, find kalman experiments, explain this, "
              "compare it with mine, can I run this, reproduce it.",
        "hi": "मैं समझ नहीं पाया। कहिए: मेरा पिछला प्रयोग साझा करो, kalman प्रयोग खोजो, इसे समझाओ, तुलना करो, दोहराओ।",
        "ta": "புரியவில்லை. சொல்லுங்கள்: என் கடைசி சோதனையைப் பகிர், kalman சோதனைகளைத் தேடு, இதை விளக்கு, ஒப்பிடு, "
              "மீண்டும் இயக்கு.",
    },
    "nothing_pending": {
        "en": "There is nothing waiting for your confirmation.",
        "hi": "पुष्टि के लिए कुछ भी लंबित नहीं है।",
        "ta": "உறுதிப்படுத்த எதுவும் காத்திருக்கவில்லை.",
    },
    "cancelled": {
        "en": "Cancelled. Nothing was changed.",
        "hi": "रद्द किया। कुछ भी नहीं बदला गया।",
        "ta": "ரத்து செய்யப்பட்டது. எதுவும் மாற்றப்படவில்லை.",
    },
    "confirm_q": {
        "en": "Say yes to go ahead, or cancel.",
        "hi": "आगे बढ़ने के लिए 'हाँ' कहें, या 'रद्द'।",
        "ta": "தொடர 'ஆம்' சொல்லுங்கள், அல்லது 'ரத்து'.",
    },
    "no_experiment": {
        "en": "I found no measured experiment to share. Run one first, or create a capsule from an events file "
              "with the CLI.",
        "hi": "साझा करने के लिए कोई मापा गया प्रयोग नहीं मिला। पहले एक प्रयोग चलाइए।",
        "ta": "பகிர அளவிடப்பட்ட சோதனை எதுவும் இல்லை. முதலில் ஒன்றை இயக்குங்கள்.",
    },
    "share_preview": {
        "en": "I will package {exp} as a capsule. {execution}. {n} ledger lines disclosed, {removed} private items "
              "removed, raw telemetry not included. It stays on this machine until you export or publish it.",
        "hi": "मैं {exp} को कैप्सूल बनाऊँगा। {execution}. {n} लेजर पंक्तियाँ साझा, {removed} निजी चीज़ें हटाई गईं, कच्चा "
              "टेलीमेट्री शामिल नहीं। निर्यात या प्रकाशन तक यह इसी मशीन पर रहेगा।",
        "ta": "{exp} ஐ கேப்ஸ்யூலாக மாற்றுவேன். {execution}. {n} லெட்ஜர் வரிகள் பகிரப்படும், {removed} தனிப்பட்ட "
              "விவரங்கள் நீக்கப்பட்டன, மூல டெலிமெட்ரி சேர்க்கப்படவில்லை. ஏற்றுமதி அல்லது வெளியீடு வரை இது இந்த "
              "கணினியிலேயே இருக்கும்.",
    },
    "shared": {
        "en": "Capsule {cid} is ready. Download it from the share panel, or say 'publish unlisted' for a link.",
        "hi": "कैप्सूल {cid} तैयार है। इसे डाउनलोड करें, या लिंक के लिए 'publish unlisted' कहें।",
        "ta": "கேப்ஸ்யூல் {cid} தயார். பதிவிறக்குங்கள், அல்லது இணைப்புக்கு 'publish unlisted' சொல்லுங்கள்.",
    },
    "vis_q": {
        "en": "Unlisted or public? Unlisted is a GitHub secret gist: not listed, but anyone with the link can read "
              "it. It is not private. Public is listed and searchable.",
        "hi": "Unlisted या public? Unlisted एक GitHub secret gist है: सूचीबद्ध नहीं, पर लिंक वाला कोई भी पढ़ सकता है। "
              "यह निजी नहीं है। Public सूचीबद्ध और खोजने योग्य है।",
        "ta": "Unlisted அல்லது public? Unlisted என்பது GitHub secret gist: பட்டியலில் இல்லை, ஆனால் இணைப்பு உள்ள "
              "எவரும் படிக்கலாம். இது தனிப்பட்டது அல்ல. Public பட்டியலிடப்பட்டு தேடக்கூடியது.",
    },
    "not_configured": {
        "en": "Publishing is not configured on this server (no TWIG_GITHUB_TOKEN). Nothing was sent. Download the "
              "capsule file and send it yourself.",
        "hi": "इस सर्वर पर प्रकाशन सेट नहीं है (TWIG_GITHUB_TOKEN नहीं)। कुछ भी नहीं भेजा गया। फ़ाइल डाउनलोड करके खुद भेजें।",
        "ta": "இந்த சர்வரில் வெளியீடு அமைக்கப்படவில்லை (TWIG_GITHUB_TOKEN இல்லை). எதுவும் அனுப்பப்படவில்லை. கோப்பைப் "
              "பதிவிறக்கி நீங்களே அனுப்புங்கள்.",
    },
    "publish_preview": {
        "en": "I will publish {cid} as a {vis} GitHub gist. {warning}.",
        "hi": "मैं {cid} को {vis} GitHub gist के रूप में प्रकाशित करूँगा। {warning}.",
        "ta": "{cid} ஐ {vis} GitHub gist ஆக வெளியிடுவேன். {warning}.",
    },
    "published": {
        "en": "Published and read back from GitHub: {url}",
        "hi": "प्रकाशित हुआ और GitHub से वापस जाँचा गया: {url}",
        "ta": "வெளியிடப்பட்டு GitHub இலிருந்து மீண்டும் சரிபார்க்கப்பட்டது: {url}",
    },
    "failed": {
        "en": "That did not work: {why}. Nothing was changed.",
        "hi": "यह नहीं हुआ: {why}. कुछ भी नहीं बदला गया।",
        "ta": "அது நடக்கவில்லை: {why}. எதுவும் மாற்றப்படவில்லை.",
    },
    "import_q": {
        "en": "Paste a gist link, or drop a .twig-capsule.json file in the import panel.",
        "hi": "Gist लिंक चिपकाएँ, या import पैनल में .twig-capsule.json फ़ाइल डालें।",
        "ta": "Gist இணைப்பை ஒட்டுங்கள், அல்லது import பகுதியில் .twig-capsule.json கோப்பை இடுங்கள்.",
    },
    "import_preview": {
        "en": "I will fetch gist {gid} from GitHub and check it. It will be imported as someone else's claim, never "
              "run, and never counted as local evidence.",
        "hi": "मैं GitHub से gist {gid} लाकर जाँचूँगा। यह किसी और का दावा माना जाएगा, चलाया नहीं जाएगा, स्थानीय "
              "साक्ष्य नहीं गिना जाएगा।",
        "ta": "GitHub இலிருந்து gist {gid} ஐப் பெற்று சரிபார்ப்பேன். இது வேறொருவரின் கூற்றாகவே இறக்குமதியாகும்; "
              "இயக்கப்படாது, உள்ளூர் சான்றாகக் கருதப்படாது.",
    },
    "imported": {
        "en": "Imported {cid}: {source}. Integrity {integrity}, chain {chain}, recomputed statistics {rederived}. "
              "Trust state: IMPORTED.",
        "hi": "{cid} आयात हुआ: {source}. Integrity {integrity}, chain {chain}, पुनर्गणना {rederived}. स्थिति: IMPORTED.",
        "ta": "{cid} இறக்குமதியானது: {source}. Integrity {integrity}, chain {chain}, மறுகணக்கீடு {rederived}. "
              "நிலை: IMPORTED.",
    },
    "found": {
        "en": "Found {n} capsule(s){q}. {top}",
        "hi": "{n} कैप्सूल मिले{q}. {top}",
        "ta": "{n} கேப்ஸ்யூல்கள் கிடைத்தன{q}. {top}",
    },
    "no_focus": {
        "en": "Which capsule? Open one, or say its id.",
        "hi": "कौन सा कैप्सूल? एक खोलें, या उसकी id बोलें।",
        "ta": "எந்த கேப்ஸ்யூல்? ஒன்றைத் திறக்கவும், அல்லது அதன் id சொல்லுங்கள்.",
    },
    "compare_need": {
        "en": "I need two capsules to compare. Open one and import or create another.",
        "hi": "तुलना के लिए दो कैप्सूल चाहिए।",
        "ta": "ஒப்பிட இரண்டு கேப்ஸ்யூல்கள் தேவை.",
    },
    "compare": {
        "en": "{a} versus {b}: {overall}. {explanation}",
        "hi": "{a} बनाम {b}: {overall}. {explanation}",
        "ta": "{a} மற்றும் {b}: {overall}. {explanation}",
    },
    "compat": {
        "en": "On device {device}: {verdict}. {missing}",
        "hi": "डिवाइस {device} पर: {verdict}. {missing}",
        "ta": "சாதனம் {device} இல்: {verdict}. {missing}",
    },
    "repro_local": {
        "en": "That capsule is your own measurement; there is nothing to reproduce.",
        "hi": "यह आपका अपना माप है; दोहराने को कुछ नहीं।",
        "ta": "இது உங்கள் சொந்த அளவீடு; மீண்டும் இயக்க எதுவும் இல்லை.",
    },
    "repro_blocked": {
        "en": "I cannot plan a reproduction on {device}: {missing}",
        "hi": "{device} पर पुनरुत्पादन की योजना नहीं बन सकती: {missing}",
        "ta": "{device} இல் மீண்டும் இயக்கத் திட்டமிட முடியாது: {missing}",
    },
    "repro_preview": {
        "en": "I will create a reproduction run for {cid} on {device}: {arms}. It will not start by itself: the "
              "start step waits for an approver, and the target's admission control and guardrail still decide.",
        "hi": "मैं {device} पर {cid} के लिए पुनरुत्पादन रन बनाऊँगा: {arms}. यह अपने आप शुरू नहीं होगा: start चरण "
              "approver की प्रतीक्षा करेगा, और लक्ष्य का admission control व guardrail ही निर्णय लेंगे।",
        "ta": "{device} இல் {cid} க்கான மறு இயக்க ஓட்டத்தை உருவாக்குவேன்: {arms}. அது தானாகத் தொடங்காது: start "
              "படி ஒப்புதலாளருக்காகக் காத்திருக்கும்; இலக்கின் admission control மற்றும் guardrail தான் முடிவு "
              "செய்யும்.",
    },
    "repro_created": {
        "en": "Run {run} created. It is waiting for approval of the start step in the approvals queue.",
        "hi": "रन {run} बना। start चरण approvals queue में अनुमोदन की प्रतीक्षा कर रहा है।",
        "ta": "ஓட்டம் {run} உருவானது. start படி approvals வரிசையில் ஒப்புதலுக்காகக் காத்திருக்கிறது.",
    },
    "forbidden": {
        "en": "Your role cannot do that here.",
        "hi": "आपकी भूमिका यह नहीं कर सकती।",
        "ta": "உங்கள் பங்கு இதைச் செய்ய முடியாது.",
    },
}


def detect_lang(text: str, hint: str | None = None) -> str:
    if hint:
        h = hint.split("-")[0].lower()
        if h in LANGS:
            return h
    if re.search(r"[ऀ-ॿ]", text):
        return "hi"
    if re.search(r"[஀-௿]", text):
        return "ta"
    return "en"


def _has(text: str, words: list[str]) -> bool:
    for w in words:
        if w.isascii() and re.fullmatch(r"[a-z' ]+", w.strip()):
            if re.search(r"(?<![a-z])" + re.escape(w.strip()) + r"(?![a-z])", text):
                return True
        elif w in text:
            return True
    return False


def classify(text: str, lang: str) -> str:
    t = " " + text.lower().strip().rstrip(".!?।") + " "
    langs = [lang] + [x for x in LANGS if x != lang]
    words = lambda k: [w for x in langs for w in LEX[k][x]]  # noqa: E731
    if len(t.split()) <= 4:
        if _has(t, words("cancel")):
            return "cancel"
        if _has(t, words("confirm")):
            return "confirm"
    for k in ORDER:
        if _has(t, words(k)):
            return k
    return "unknown"


def _say(key: str, lang: str, **kw) -> str:
    return T[key].get(lang, T[key]["en"]).format(**kw)


class Assistant:
    def __init__(self, sys):
        self.sys = sys
        self.x = sys.exchange
        self.s = sys.store
        self.focus: dict[str, str] = {}

    # ------------------------------------------------------------ helpers --
    def _reply(self, intent: str, lang: str, say: str, **extra) -> dict:
        return {"intent": intent, "lang": lang, "say": say, "pending": None, **extra}

    def _pend(self, user: dict, action: str, args: dict, summary: str) -> dict:
        now = time.time()
        pid = "pa_" + secrets.token_hex(6)
        self.s.x("DELETE FROM exchange_pending WHERE principal=? OR expires<?", (user["id"], now))
        self.s.x("INSERT INTO exchange_pending (id, principal, action, args, summary, created, expires) "
                 "VALUES (?,?,?,?,?,?,?)", (pid, user["id"], action, dumps(args), summary, now, now + PENDING_TTL_S))
        self.sys.journal.append("assistant_pending", actor=user["id"], subject=pid, action=action)
        return {"id": pid, "action": action, "summary": summary, "expires_in_s": PENDING_TTL_S}

    def _take(self, user: dict, pid: str | None) -> dict | None:
        import json
        now = time.time()
        if pid:
            r = self.s.one("SELECT * FROM exchange_pending WHERE id=? AND principal=?", (pid, user["id"]))
        else:
            r = self.s.one("SELECT * FROM exchange_pending WHERE principal=? ORDER BY created DESC LIMIT 1",
                           (user["id"],))
        if not r:
            return None
        self.s.x("DELETE FROM exchange_pending WHERE id=?", (r["id"],))  # single use, even if expired
        if r["expires"] < now:
            return None
        r["args"] = json.loads(r["args"])
        return r

    def _capsule_ref(self, text: str, user: dict, focus: str | None) -> str | None:
        m = re.findall(r"tc1-[0-9a-f]{4,24}", text.lower())
        if m:
            return m[0]
        if focus:
            return focus
        return self.focus.get(user["id"])

    def _can(self, user: dict, perm: str) -> bool:
        return self.sys.identity.can(user, perm)

    # -------------------------------------------------------------- entry --
    def handle(self, text: str, user: dict, lang: str | None = None, focus: str | None = None) -> dict:
        text = (text or "").strip()[:1000]
        lang = detect_lang(text, lang)
        intent = classify(text, lang)
        if focus:
            self.focus[user["id"]] = focus
        self.sys.journal.append("assistant_utterance", actor=user["id"], intent=intent, lang=lang)
        try:
            return getattr(self, "_i_" + intent)(text, user, lang, focus)
        except KeyError as e:
            return self._reply(intent, lang, _say("failed", lang, why=f"not found ({e.args[0] if e.args else e})"))
        except (ExchangeError, C.CapsuleError) as e:
            return self._reply(intent, lang, _say("failed", lang, why="; ".join(e.reasons)[:300]))

    def confirm(self, user: dict, pid: str | None = None, lang: str = "en") -> dict:
        from .share import ShareError
        p = self._take(user, pid)
        if not p:
            return self._reply("confirm", lang, _say("nothing_pending", lang))
        a, act = p["args"], p["action"]
        self.sys.journal.append("assistant_confirmed", actor=user["id"], subject=p["id"], action=act)
        try:
            if act == "share":
                if not self._can(user, "intent"):
                    return self._reply("share", lang, _say("forbidden", lang))
                r = self.x.create(user=user, dataset=a["dataset"], exp=a["exp"], publisher=a.get("publisher"))
                self.focus[user["id"]] = r["capsule_id"]
                return self._reply("share", lang, _say("shared", lang, cid=r["capsule_id"]), done=r,
                                   capsule=r["capsule_id"])
            if act == "publish":
                if not self._can(user, "intent"):
                    return self._reply("publish", lang, _say("forbidden", lang))
                r = self.x.publish(a["capsule"], a["visibility"], user=user, confirmed=True)
                return self._reply("publish", lang, _say("published", lang, url=r["url"]), done=r,
                                   capsule=a["capsule"])
            if act == "import":
                if not self._can(user, "intent"):
                    return self._reply("import", lang, _say("forbidden", lang))
                r = self.x.import_url(a["url"], user=user)
                self.focus[user["id"]] = r["capsule_id"]
                ass = r["assessment"]
                return self._reply("import", lang, _say("imported", lang, cid=r["capsule_id"],
                                                        source=C.SOURCE_TEXT[ass["source"]],
                                                        integrity=ass["integrity"], chain=ass["chain"],
                                                        rederived=ass["rederived"]), done=r, capsule=r["capsule_id"])
            if act == "reproduce":
                if not self._can(user, "intent"):
                    return self._reply("reproduce", lang, _say("forbidden", lang))
                r = self.x.reproduce(a["capsule"], user, a["device"])
                return self._reply("reproduce", lang, _say("repro_created", lang, run=r["run"]), done=r,
                                   run=r["run"], capsule=a["capsule"])
        except ShareError as e:
            key = "not_configured" if e.kind == "not_configured" else None
            return self._reply(act, lang, _say(key, lang) if key else _say("failed", lang, why=str(e)),
                               error_kind=e.kind)
        except (ExchangeError, C.CapsuleError) as e:
            return self._reply(act, lang, _say("failed", lang, why="; ".join(e.reasons)[:300]))
        except PermissionError as e:
            return self._reply(act, lang, _say("failed", lang, why=str(e)))
        return self._reply(act, lang, _say("failed", lang, why="unknown action"))

    def cancel(self, user: dict, pid: str | None = None, lang: str = "en") -> dict:
        p = self._take(user, pid)
        if p:
            self.sys.journal.append("assistant_cancelled", actor=user["id"], subject=p["id"], action=p["action"])
        return self._reply("cancel", lang, _say("cancelled", lang) if p else _say("nothing_pending", lang))

    # ------------------------------------------------------------ intents --
    def _i_confirm(self, text, user, lang, focus):
        return self.confirm(user, None, lang)

    def _i_cancel(self, text, user, lang, focus):
        return self.cancel(user, None, lang)

    def _i_help(self, text, user, lang, focus):
        return self._reply("help", lang, _say("help", lang))

    def _i_unknown(self, text, user, lang, focus):
        return self._reply("unknown", lang, _say("unknown", lang))

    def _i_share(self, text, user, lang, focus):
        if not self._can(user, "intent"):
            return self._reply("share", lang, _say("forbidden", lang))
        exps = self.x.experiments()
        if not exps:
            return self._reply("share", lang, _say("no_experiment", lang))
        low = text.lower()
        pick = next((e for e in exps if e["exp"].lower() in low), None) or exps[0]
        built = self.x.preview(dataset=pick["dataset"], exp=pick["exp"], publisher=user["name"])
        pv = built["preview"]
        ent = ((built["capsule"].get("evidence") or {}).get("chain") or {}).get("entries") or []
        summary = _say("share_preview", lang, exp=pick["exp"], execution=pv["execution"],
                       n=sum(1 for e in ent if "line" in e), removed=len(pv["removed"]))
        p = self._pend(user, "share", {"dataset": pick["dataset"], "exp": pick["exp"], "publisher": user["name"]},
                       summary)
        return self._reply("share", lang, summary + " " + _say("confirm_q", lang), pending=p, preview=pv)

    def _i_publish(self, text, user, lang, focus):
        from .share import GistProvider
        if not self._can(user, "intent"):
            return self._reply("publish", lang, _say("forbidden", lang))
        ref = self._capsule_ref(text, user, focus)
        if not ref:
            mine = self.x.sections(user)["mine"]
            ref = mine[0]["id"] if mine else None
        if not ref:
            return self._reply("publish", lang, _say("no_focus", lang))
        r = self.x.resolve(ref, user)
        low = text.lower()
        vis = next((v for v, ws in VIS_WORDS.items() if _has(" " + low + " ", ws)), None)
        if not vis:
            return self._reply("publish", lang, _say("vis_q", lang), capsule=r["id"], needs="visibility")
        if not GistProvider().configured:
            return self._reply("publish", lang, _say("not_configured", lang), capsule=r["id"],
                               error_kind="not_configured")
        warning = ("Unlisted is not private: anyone with the link can read it" if vis == "unlisted"
                   else "Public: listed on your GitHub profile and searchable")
        summary = _say("publish_preview", lang, cid=r["id"], vis=vis, warning=warning)
        p = self._pend(user, "publish", {"capsule": r["id"], "visibility": vis}, summary)
        return self._reply("publish", lang, summary + " " + _say("confirm_q", lang), pending=p, capsule=r["id"])

    def _i_import(self, text, user, lang, focus):
        from .share import ShareError, gist_id_from_url
        if not self._can(user, "intent"):
            return self._reply("import", lang, _say("forbidden", lang))
        m = re.search(r"https://\S+|\b[0-9a-f]{20,40}\b", text)
        if not m:
            return self._reply("import", lang, _say("import_q", lang), needs="link")
        try:
            gid = gist_id_from_url(m.group(0).rstrip(").,"))
        except ShareError as e:
            return self._reply("import", lang, _say("failed", lang, why=str(e)), error_kind=e.kind)
        summary = _say("import_preview", lang, gid=gid)
        p = self._pend(user, "import", {"url": gid}, summary)
        return self._reply("import", lang, summary + " " + _say("confirm_q", lang), pending=p)

    def _i_search(self, text, user, lang, focus):
        stop = set(" ".join(w for k in ("search",) for x in LANGS for w in LEX[k][x]).split()) | {
            "me", "my", "the", "all", "experiments", "experiment", "capsules", "capsule", "for", "with", "about",
            "प्रयोग", "कैप्सूल", "சோதனைகளைத்", "சோதனை", "கேப்ஸ்யூல்"}
        words = [w for w in re.findall(r"[\w.-]+", text.lower()) if w not in stop and len(w) > 1]
        filters = {}
        if any(w in text.lower() for w in ("qnx",)) and "sim" not in text.lower():
            filters["source"] = "qnx_target"
        words = [w for w in words if w not in ("qnx",)]
        hits = self.x.search(user, " ".join(words), **filters)
        if not hits and words:
            hits = [h for w in words for h in self.x.search(user, w, **filters)]
            seen, uniq = set(), []
            for h in hits:
                if h["id"] not in seen:
                    seen.add(h["id"])
                    uniq.append(h)
            hits = uniq
        top = "; ".join(f"{h['title']} ({h['verdict'] or '?'}, {'simulated' if h['simulated'] else h['source']})"
                        for h in hits[:3])
        q = f" for '{' '.join(words)}'" if words else ""
        if hits:
            self.focus[user["id"]] = hits[0]["id"]
        return self._reply("search", lang, _say("found", lang, n=len(hits), q=q, top=top), results=hits[:20])

    def _i_explain(self, text, user, lang, focus):
        ref = self._capsule_ref(text, user, focus) or "latest"
        r = self.x.resolve(ref, user)
        self.focus[user["id"]] = r["id"]
        return self._reply("explain", lang, self.x.explain(r["id"], user), capsule=r["id"],
                           note=None if lang == "en" else "explanation text is generated in English")

    def _i_compare(self, text, user, lang, focus):
        ids = re.findall(r"tc1-[0-9a-f]{4,24}", text.lower())
        a = ids[0] if ids else self._capsule_ref(text, user, focus)
        b = ids[1] if len(ids) > 1 else None
        if a and not b:
            ra = self.x.resolve(a, user)
            others = [c for c in self.x.related(ra["id"], user)] or \
                     [c for c in self.x.search(user) if c["id"] != ra["id"]]
            mine = [c for c in others if c["origin"] == "local"]
            b = (mine or others or [{}])[0].get("id")
            a = ra["id"]
        if not a or not b:
            return self._reply("compare", lang, _say("compare_need", lang))
        r = self.x.compare(a, b, user)
        return self._reply("compare", lang, _say("compare", lang, a=r["a"]["id"], b=r["b"]["id"],
                                                 overall=r["overall"], explanation=r["explanation"]), compare=r)

    def _device(self, text: str) -> str:
        devs = list(self.sys.devices)
        return next((d for d in devs if d.lower() in text.lower()), devs[0] if devs else "default")

    def _i_compat(self, text, user, lang, focus):
        ref = self._capsule_ref(text, user, focus)
        if not ref:
            return self._reply("compat", lang, _say("no_focus", lang))
        dev = self._device(text)
        r = self.x.compatibility(ref, dev, user)
        verdict = "reproducible here" if r["reproducible"] else "not reproducible here yet"
        missing = ("Missing: " + "; ".join(r["missing"])) if r["missing"] else \
            "Results would still not transfer automatically: only a local run counts."
        return self._reply("compat", lang, _say("compat", lang, device=dev, verdict=verdict, missing=missing),
                           compat=r, capsule=r["capsule"])

    def _i_reproduce(self, text, user, lang, focus):
        if not self._can(user, "intent"):
            return self._reply("reproduce", lang, _say("forbidden", lang))
        ref = self._capsule_ref(text, user, focus)
        if not ref:
            return self._reply("reproduce", lang, _say("no_focus", lang))
        r = self.x.resolve(ref, user)
        if r["origin"] == "local":
            return self._reply("reproduce", lang, _say("repro_local", lang), capsule=r["id"])
        dev = self._device(text)
        c = self.x.compatibility(r["id"], dev, user)
        if not c["reproducible"]:
            return self._reply("reproduce", lang, _say("repro_blocked", lang, device=dev,
                                                       missing="; ".join(c["missing"])), compat=c, capsule=r["id"])
        spec = c["plan"]["spec"]
        arms = f"flag {spec['key']}: {spec['control']} versus {spec['treatment']}, {spec['blocks']} blocks"
        summary = _say("repro_preview", lang, cid=r["id"], device=dev, arms=arms)
        p = self._pend(user, "reproduce", {"capsule": r["id"], "device": dev}, summary)
        return self._reply("reproduce", lang, summary + " " + _say("confirm_q", lang), pending=p, compat=c,
                           capsule=r["id"])
