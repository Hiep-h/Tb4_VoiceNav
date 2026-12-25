"""Turn a Vietnamese transcript into one of the team's voice intents
(docs/interfaces.md section 2) with source and destination stations.

Pure Python (no ROS) so it can be unit-tested.

Order of checks (first match wins):
  PAUSE               "dừng lại", "tạm dừng", "đứng lại", "chờ đã"
  CHANGE_DESTINATION  "đổi/chuyển/thay ... (sang) trạm C"   (needs a station)
  CANCEL              "hủy", "không cần nữa", "thôi"
  RESUME              "tiếp tục", "đi tiếp"                 (no station named)
  GET_STATUS          "đến đâu rồi", "trạng thái", "xong chưa"
  CREATE_DELIVERY     a station is named: "mang từ trạm A đến trạm B", "giao đến B"
  UNKNOWN             nothing above (e.g. a place that is not a station)

Keywords are matched on the accented text, because after accent removal
"dừng"/"đúng"/"dùng" and "từ"/"tủ" collapse to the same word.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field, replace

from rapidfuzz import fuzz

from voice_person_perception.contract import (
    INTENT_CANCEL,
    INTENT_CHANGE_DESTINATION,
    INTENT_CONFIRM_LOADED,
    INTENT_CONFIRM_UNLOADED,
    INTENT_CREATE_DELIVERY,
    INTENT_GET_BATTERY,
    INTENT_GET_STATUS,
    INTENT_GO_DOCK,
    INTENT_NO,
    INTENT_PAUSE,
    INTENT_RESUME,
    INTENT_UNKNOWN,
    INTENT_VERIFY_PIN,
    INTENT_YES,
)


def _words(*phrases):
    return re.compile(r'(?<!\w)(' + '|'.join(phrases) + r')(?!\w)')


_PAUSE_RE = _words('dừng lại', 'tạm dừng', 'dừng', 'ngừng', 'đứng lại', 'đứng yên',
                   'khẩn cấp', 'chờ đã', 'đợi đã', 'khoan đã', 'stop')
_PAUSE_PLAIN_RE = _words('dung lai', 'tam dung', 'ngung', 'dung yen', 'stop')
# "chuyển hàng / chuyển đồ" means deliver, not "change the destination"
_CHANGE_RE = re.compile(r'(?<!\w)(đổi|thay|chuyển(?!\s+(hàng|đồ|gói|thùng|giúp)))(?!\w)')
_CHANGE_PLAIN_RE = re.compile(
    r'(?<!\w)(doi dich|doi sang|thay doi|chuyen(?!\s+(hang|do|goi|thung|giup)))(?!\w)')
_CANCEL_RE = _words('hủy', 'huỷ', 'bỏ qua', 'không cần')
_CANCEL_PLAIN_RE = _words('huy', 'bo qua', 'khong can')
# "thôi" alone cancels ("thôi, không giao nữa"), but "giao đến B thôi" is an order
_CANCEL_WEAK_RE = _words('thôi')
_CANCEL_WEAK_PLAIN_RE = _words('thoi')
# how much battery is left (before "sạc pin": "pin còn bao nhiêu" is a question)
_BATTERY_RE = _words('pin còn bao nhiêu', 'còn bao nhiêu pin', 'pin bao nhiêu',
                     'bao nhiêu phần trăm pin', 'pin còn mấy', 'mức pin', 'kiểm tra pin',
                     'xem pin', 'pin thế nào', 'pin sao rồi', 'pin còn nhiều không',
                     'hỏi pin', 'pin còn không')
_BATTERY_PLAIN_RE = _words('pin con bao nhieu', 'con bao nhieu pin', 'pin bao nhieu',
                           'muc pin', 'kiem tra pin', 'xem pin', 'pin the nao')
# go and charge: drive to the dock station, then Create 3 docks by itself
# Any way of naming the charging place means "go and dock" (not a delivery to S, which
# would stop in front of the dock and wait for "mời nhận hàng").
_DOCK_RE = _words('về sạc', 'đi sạc', 'sạc pin', 'nạp pin', 'về dock', 'vào dock',
                  'đi dock', 'trạm sạc', 'chỗ sạc', 'điểm sạc', 'nơi sạc', 'đế sạc')
_DOCK_PLAIN_RE = _words('ve sac', 'di sac', 'sac pin', 'nap pin', 've dock', 'vao dock',
                        'tram sac', 'cho sac', 'diem sac')
_RESUME_RE = _words('tiếp tục', 'đi tiếp', 'chạy tiếp', 'tiếp đi', 'giao tiếp')
_RESUME_PLAIN_RE = _words('tiep tuc', 'di tiep', 'chay tiep')
_STATUS_RE = _words('trạng thái', 'đến đâu', 'tới đâu', 'ở đâu', 'bao giờ', 'khi nào',
                    'bao lâu', 'xong chưa', 'đến chưa', 'tới chưa', 'giao chưa', 'thế nào rồi')
_STATUS_PLAIN_RE = _words('trang thai', 'den dau', 'toi dau', 'bao gio', 'khi nao',
                          'bao lau', 'xong chua')

# confirming at a station by voice: said when it is done ("đã", "xong", "rồi")
_LOADED_RE = _words('đã bỏ hàng', 'bỏ hàng xong', 'bỏ hàng rồi', 'đã đặt hàng lên',
                    'đặt hàng xong', 'đặt hàng rồi', 'đã để hàng', 'để hàng xong',
                    'để hàng rồi', 'xếp hàng xong', 'chất hàng xong', 'hàng lên rồi',
                    'đã cho hàng lên', 'bỏ lên rồi', 'đặt lên rồi')
_LOADED_PLAIN_RE = _words('da bo hang', 'bo hang xong', 'bo hang roi', 'dat hang xong',
                          'de hang xong', 'xep hang xong', 'hang len roi')
_UNLOADED_RE = _words('đã nhận hàng', 'nhận hàng rồi', 'nhận hàng xong', 'đã lấy hàng',
                      'lấy hàng rồi', 'lấy hàng xong', 'nhận được hàng', 'đã nhận được',
                      'nhận được rồi', 'lấy xong rồi', 'lấy ra rồi', 'đã lấy ra')
_UNLOADED_PLAIN_RE = _words('da nhan hang', 'nhan hang roi', 'nhan hang xong',
                            'da lay hang', 'lay hang roi', 'lay hang xong')
# the same step in words that also turn up in an order ("đã đặt hàng từ A đến B"), so
# they only count when no station is named
_LOADED_WEAK_RE = _words('đã đặt hàng', 'đã đặt đồ', 'xác nhận đặt hàng', 'xác nhận bỏ hàng',
                         'xác nhận để hàng')
_LOADED_WEAK_PLAIN_RE = _words('da dat hang', 'xac nhan dat hang', 'xac nhan bo hang')
_UNLOADED_WEAK_RE = _words('đã nhận đơn', 'nhận đơn rồi', 'đã lấy đơn', 'đã nhận đồ',
                           'đã lấy đồ', 'xác nhận nhận', 'xác nhận lấy')
_UNLOADED_WEAK_PLAIN_RE = _words('da nhan don', 'nhan don roi', 'da lay don',
                                 'xac nhan nhan hang', 'xac nhan nhan don',
                                 'xac nhan lay hang')
# a short answer to the robot's question ("Lấy ở A giao tới C, đúng không?"): the whole
# sentence must be one of these (a particle around it allowed), never a word inside an order
YES_PHRASES = ('đúng', 'đúng rồi', 'đúng vậy', 'phải', 'phải rồi', 'chính xác', 'có', 'ừ',
               'ừ đúng', 'ok', 'oke', 'okay', 'đồng ý', 'xác nhận', 'xác nhận đơn',
               'xác nhận đơn hàng', 'xác nhận hàng', 'xác nhận rồi',
               'đã xác nhận', 'được', 'được rồi',
               'vâng', 'vâng đúng rồi', 'chuẩn', 'chuẩn rồi', 'xong', 'xong rồi', 'rồi')
NO_PHRASES = ('không', 'không phải', 'không đúng', 'sai', 'sai rồi', 'nhầm', 'nhầm rồi',
              'chưa', 'chưa xong', 'chưa đúng')
_PARTICLES = {'ạ', 'à', 'nhé', 'nha', 'nhá', 'ơi', 'em', 'anh', 'chị', 'robot', 'rô', 'bốt',
              'đi', 'mà', 'luôn', 'nhỉ', 'đó', 'đấy'}

# who the goods are for: "giao tới B cho anh Hùng", "người nhận là chị Lan"
HONORIFICS = {'anh', 'chị', 'em', 'bạn', 'cô', 'thầy', 'chú', 'ông', 'bà', 'bác', 'cậu',
              'dì', 'mợ'}
_NOT_A_NAME = {'tôi', 'mình', 'tao', 'tớ', 'ở', 'tại', 'đến', 'tới', 'sang', 'về', 'ra',
               'vào', 'qua', 'trạm', 'điểm', 'vị', 'nhé', 'ạ', 'với', 'và', 'luôn', 'nha',
               'cho', 'từ', 'giao', 'hàng', 'đồ', 'người', 'nhận', 'là', 'robot', 'ấy', 'đó',
               'này', 'kia', 'được', 'không', 'nhanh', 'ngay', 'gấp', 'cái', 'chuyến'}

# Word right before a station that says what the station is for.
SOURCE_MARKERS = {'từ', 'ở', 'tại'}
DEST_MARKERS = {'đến', 'tới', 'sang', 'về', 'ra', 'vào', 'qua', 'cho'}
SOURCE_MARKERS_PLAIN = {'tu', 'tai'}
DEST_MARKERS_PLAIN = {'den', 'toi', 'sang', 've', 'vao', 'qua', 'cho'}
# Words the recogniser puts where "tới" was said ("giao tuyến C" for "giao tới C"): read
# as a destination marker too, but the order then always waits for a person to approve.
WEAK_DEST_MARKERS = {'tuyến'}
WEAK_DEST_MARKERS_PLAIN = {'tuyen'}

# How a single-letter station id may be heard when said without "trạm":
# "đến B" may come back as "đến b", "đến bê" or "đến bờ".
SPOKEN_LETTERS = {          # text without accents (ASR gave none): ambiguous, so these
    'a': ('a',),            # always ask to confirm (see match_stations)
    'b': ('b', 'be', 'bo'),
    'c': ('c', 'xe', 'ce', 'xi'),
    'd': ('d', 'de', 'do'),
}
# With accents the reading must be exact: "về ạ" (polite particle), "ra xe" (vehicle),
# "về đó" (there) and "ra bể" are ordinary words, not stations A, C, D, B.
SPOKEN_LETTERS_ACCENTED = {
    'a': ('a',),
    'b': ('b', 'bê', 'bờ', 'bi'),
    'c': ('c', 'xê', 'cê', 'xi', 'xờ'),
    'd': ('d', 'đê', 'dê', 'đờ'),     # not "đi": "về đi", "vào đi" mean "go"/"come in"
}
LETTER_SCORE = 1.0          # "đến b": the letter itself after a marker
SPOKEN_LETTER_SCORE = 0.9   # "đến bê": a reading of it (asks to confirm)


def _nfc_lower(text):
    return unicodedata.normalize('NFC', text).lower()


def normalize(text):
    """Lowercase, drop accents (including đ) and punctuation."""
    text = _nfc_lower(text).replace('đ', 'd')
    text = unicodedata.normalize('NFD', text)
    text = ''.join(c for c in text if unicodedata.category(c) != 'Mn')
    text = re.sub(r'[^a-z0-9\s]', ' ', text)
    return ' '.join(text.split())


# without accents only the phrases that cannot be anything else ("dung roi" may be
# "dừng rồi", stopped)
_YES_PLAIN = {'ok', 'oke', 'okay', 'dong y', 'xac nhan', 'xac nhan don', 'xac nhan don hang',
              'chinh xac', 'vang', 'vang dung roi'}
_NO_PLAIN = {'khong', 'khong phai', 'khong dung', 'sai roi'}


# the order's code at the drop-off: "mã PIN 4 8 2 9", "mã nhận hàng là bốn tám hai chín"
_PIN_WORDS = {'mã', 'pin', 'pìn', 'ma', 'mật', 'khẩu', 'code', 'cốt'}
_DIGIT_WORDS = {'không': '0', 'khong': '0', 'linh': '0', 'một': '1', 'mốt': '1', 'mot': '1',
                'hai': '2', 'ba': '3', 'bốn': '4', 'tư': '4', 'bon': '4', 'năm': '5',
                'lăm': '5', 'nam': '5', 'sáu': '6', 'sau': '6', 'bảy': '7', 'bẩy': '7',
                'bay': '7', 'tám': '8', 'tam': '8', 'chín': '9', 'chin': '9'}


def find_pin(text):
    """4 digits said after "mã" / "PIN" ("mã 4829", "pin bốn tám hai chín", "mã 48 29"),
    else None. Without such a word, numbers are not taken as a code."""
    words = re.sub(r'[^\w\s]', ' ', _nfc_lower(text)).split()
    if not any(w in _PIN_WORDS for w in words):
        return None
    start = max(i for i, w in enumerate(words) if w in _PIN_WORDS)
    digits = ''
    for w in words[start + 1:]:
        if w.isdigit():
            digits += w
        elif w in _DIGIT_WORDS:
            digits += _DIGIT_WORDS[w]
        elif digits:
            break
    return digits if len(digits) == 4 else None


# words around a code that is said on its own: "4829 ạ", "đây 4829 nhé", "số là 4829"
_CODE_FILLERS = {'là', 'số', 'của', 'tôi', 'mình', 'đây', 'này', 'nhận', 'hàng', 'đơn', 'dạ',
                 'vâng', 'thưa', 'xác', 'xin', 'chào', 'la', 'so', 'cua', 'toi', 'day'}


def find_code(text):
    """(code, alone): the only run of exactly 4 digits in the sentence, said as numbers or
    words, else None; alone: nothing else was said except particles and fillers. Unlike
    find_pin no "mã" is needed, so the caller decides whether a code is expected now."""
    runs, digits, alone = [], '', True
    for w in re.sub(r'[^\w\s]', ' ', _nfc_lower(text)).split():
        if w.isdigit() or w in _DIGIT_WORDS:
            digits += w if w.isdigit() else _DIGIT_WORDS[w]
            continue
        if digits:
            runs.append(digits)
            digits = ''
        alone = alone and (w in _PARTICLES or w in _CODE_FILLERS or w in _PIN_WORDS)
    if digits:
        runs.append(digits)
    codes = [r for r in runs if len(r) == 4]
    if len(codes) != 1:
        return None, False
    return codes[0], alone and len(runs) == 1


def _short_answer(text):
    """'YES', 'NO' or None for a sentence that is only a yes / no answer."""
    accented = [t for t in re.sub(r'[^\w\s]', ' ', _nfc_lower(text)).split()
                if t not in _PARTICLES]
    if not accented or len(accented) > 4:
        return None
    said = ' '.join(accented)
    plain = normalize(said)
    if said in YES_PHRASES or (said == plain and plain in _YES_PLAIN):
        return INTENT_YES
    if said in NO_PHRASES or (said == plain and plain in _NO_PLAIN):
        return INTENT_NO
    return None


def find_recipient(text):
    """(name, index of the last token of the name) after "cho" / "người nhận (là)",
    or (None, None). "giao tới B cho anh Hùng" -> "Hùng"; "giao cho C" -> None (a station
    letter is not a name); "cho tôi" -> None."""
    words = re.sub(r'[^\w\s]', ' ', _nfc_lower(text)).split()
    original = re.sub(r'[^\w\s]', ' ', unicodedata.normalize('NFC', text)).split()
    for i, w in enumerate(words):
        if w == 'cho':
            j = i + 1
        elif w == 'nhận' and i > 0 and words[i - 1] == 'người':
            j = i + 2 if i + 1 < len(words) and words[i + 1] == 'là' else i + 1
        else:
            continue
        if j < len(words) and words[j] in HONORIFICS and j + 1 < len(words):
            j += 1
        name = []
        k = j
        while k < len(words) and len(name) < 2 and words[k] not in _NOT_A_NAME and \
                not words[k].isdigit():
            name.append(original[k])
            k += 1
        if not name:
            continue
        if len(name) == 1 and len(normalize(name[0])) <= 2 and \
                normalize(name[0]) in {r for rs in SPOKEN_LETTERS.values() for r in rs}:
            continue          # "giao cho C", "cho bê": a station, not a person
        return ' '.join(n[:1].upper() + n[1:] for n in name), k - 1
    return None, None


def _tokens(text):
    """Accented and unaccented tokens with the same indices."""
    accented = re.sub(r'[^\w\s]', ' ', _nfc_lower(text)).split()
    plain = [normalize(t) for t in accented]
    keep = [i for i, p in enumerate(plain) if p]
    return [accented[i] for i in keep], [plain[i] for i in keep]


@dataclass(frozen=True)
class Destination:
    id: str
    name: str
    aliases: tuple


def load_destinations(data):
    destinations = []
    for item in data['destinations']:
        name = item.get('name', item['id'])
        phrases = [name] + list(item.get('aliases', []))
        aliases = tuple(dict.fromkeys(normalize(p) for p in phrases if normalize(p)))
        destinations.append(Destination(str(item['id']), name, aliases))
    return destinations


def _is_strict(token):
    """Letters and numbers: "trạm a" vs "trạm b", "phòng 101" vs "phòng 102"."""
    return token.isdigit() or len(token) == 1


def _must_match(token):
    """Alias words that must be heard exactly: letters, numbers and short
    readings like "bê", "đê", "xê" ("diem de" must not match "di den")."""
    return _is_strict(token) or len(token) <= 2


def best_alias_match(alias, utterance_tokens):
    """(score 0-100, start index) of an alias against windows of the utterance.

    Digits and single letters must match exactly, otherwise "tram a" and
    "tram b" would score 83 against each other.
    """
    alias_tokens = alias.split()
    n = len(alias_tokens)
    best, start = 0.0, None
    for size in sorted({max(1, n - 1), n, n + 1}):
        for i in range(len(utterance_tokens) - size + 1):
            window = utterance_tokens[i:i + size]
            if not all(t in window for t in alias_tokens if _must_match(t)):
                continue
            # "trạm e" must not match "trạm bê": a letter or number the alias
            # does not have rules the window out.
            if any(_is_strict(t) and t not in alias_tokens for t in window):
                continue
            # every word of the alias must be heard ("ra xe" is not "trạm xe": "ra" is
            # not "trạm"; "đi về ạ" is not "điểm a"). Tone slips still pass ("tràm").
            if any(len(t) >= 3 and max(fuzz.ratio(t, w) for w in window) < 75
                   for t in alias_tokens):
                continue
            score = fuzz.ratio(alias, ' '.join(window))
            if score > best:
                best, start = score, i
    return best, start


def score_alias(alias, utterance_tokens):
    return best_alias_match(alias, utterance_tokens)[0]


@dataclass
class StationMatch:
    id: str
    score: float      # 0-1
    start: int        # token index where the match begins
    role: str | None  # 'source', 'dest' or None (no marker before it)
    weak: bool = False  # the marker was a misheard word ("tuyến"): ask to confirm


def _role(i, accented, plain, has_accents):
    if i is None or i == 0:
        return None
    before = accented[i - 1] if has_accents else plain[i - 1]
    if before in (SOURCE_MARKERS if has_accents else SOURCE_MARKERS_PLAIN):
        return 'source'
    if before in (DEST_MARKERS if has_accents else DEST_MARKERS_PLAIN):
        return 'dest'
    if before in (WEAK_DEST_MARKERS if has_accents else WEAK_DEST_MARKERS_PLAIN):
        return 'dest'
    return None


def _weak(i, accented, plain, has_accents):
    if i is None or i == 0:
        return False
    before = accented[i - 1] if has_accents else plain[i - 1]
    return before in (WEAK_DEST_MARKERS if has_accents else WEAK_DEST_MARKERS_PLAIN)


def match_stations(text, destinations):
    """Best match of every destination in the text, best score first."""
    accented, plain = _tokens(text)
    has_accents = accented != plain
    markers = (SOURCE_MARKERS | DEST_MARKERS | WEAK_DEST_MARKERS) if has_accents else (
        SOURCE_MARKERS_PLAIN | DEST_MARKERS_PLAIN | WEAK_DEST_MARKERS_PLAIN)
    words = accented if has_accents else plain
    out = []
    for dest in destinations:
        score, start = 0.0, None
        for alias in dest.aliases:
            s, i = best_alias_match(alias, plain)
            if s / 100.0 > score:
                score, start = s / 100.0, i
        letter = dest.id.lower()
        readings = (SPOKEN_LETTERS_ACCENTED if has_accents else SPOKEN_LETTERS)
        for reading in readings.get(letter, ()):   # bare letter after a marker
            value = LETTER_SCORE if reading == letter and has_accents else \
                SPOKEN_LETTER_SCORE                 # no accents: "a" may be "ạ", ask
            for i in range(1, len(words)):
                if words[i] == reading and words[i - 1] in markers and value > score:
                    score, start = value, i
        # role: the word right before the match ("từ | trạm A", "đến | b")
        out.append(StationMatch(dest.id, score, start,
                                _role(start, accented, plain, has_accents),
                                _weak(start, accented, plain, has_accents)))
    out.sort(key=lambda m: m.score, reverse=True)
    return out


@dataclass
class ParseResult:
    intent: str
    destination: str | None
    confidence: float
    needs_confirm: bool
    candidates: list = field(default_factory=list)
    source: str | None = None
    recipient: str | None = None
    pin: str | None = None


def _has_accents(text):
    folded = _nfc_lower(text)
    return 'đ' in folded or any(unicodedata.category(c) == 'Mn'
                                for c in unicodedata.normalize('NFD', folded))


def _search(accented_re, plain_re, text):
    folded = _nfc_lower(text)
    if accented_re.search(folded):
        return True
    # unaccented ASR output ("dung lai."): punctuation must not hide it
    return not _has_accents(text) and plain_re.search(normalize(text)) is not None


def parse_utterance(text, destinations, asr_conf=1.0, accept=0.75,
                    confident=0.97, margin=0.10, min_asr_conf=0.6):
    """The command in a sentence. A 4-digit code said without "mã" is VERIFY_PIN when it is
    the whole sentence; inside another sentence it only goes along in `pin`, and
    mission_manager uses it if the robot is waiting for that code."""
    result = _parse(text, destinations, asr_conf, accept, confident, margin, min_asr_conf)
    if result.pin or result.intent in (INTENT_PAUSE, INTENT_CANCEL):
        return result
    code, alone = find_code(text)
    if code and alone:           # "bốn tám hai chín" may also look like a station name
        conf = min(max(asr_conf, 0.0), 1.0)
        return ParseResult(INTENT_VERIFY_PIN, None, conf, conf < min_asr_conf, [], pin=code)
    return replace(result, pin=code) if code else result


def _parse(text, destinations, asr_conf, accept, confident, margin, min_asr_conf):
    asr_conf = min(max(asr_conf, 0.0), 1.0)

    def keyword(intent):
        # a stop always goes through; anything else heard badly is confirmed first
        unsure = intent != INTENT_PAUSE and asr_conf < min_asr_conf
        return ParseResult(intent, None, asr_conf, unsure, [])

    if _search(_PAUSE_RE, _PAUSE_PLAIN_RE, text):
        return keyword(INTENT_PAUSE)
    pin = find_pin(text)
    if pin:
        return replace(keyword(INTENT_VERIFY_PIN), pin=pin)
    answer = _short_answer(text)
    if answer:
        return keyword(answer)
    if _search(_UNLOADED_RE, _UNLOADED_PLAIN_RE, text):
        return keyword(INTENT_CONFIRM_UNLOADED)
    if _search(_LOADED_RE, _LOADED_PLAIN_RE, text):
        return keyword(INTENT_CONFIRM_LOADED)

    recipient, name_end = find_recipient(text)
    matches = match_stations(text, destinations)
    if recipient is not None:
        # "giao cho anh Hùng ở B": "ở B" right after the name is where Hùng is, i.e.
        # the destination (on its own "ở B" would read as the pickup station)
        matches = [replace(m, role='dest') if m.role == 'source' and m.start == name_end + 2
                   else m for m in matches]
    found = [m for m in matches if m.score >= accept and m.start is not None]
    candidates = [{'station': m.id, 'score': round(m.score, 2)}
                  for m in matches[:3] if m.score > 0]

    if not found and _search(_UNLOADED_WEAK_RE, _UNLOADED_WEAK_PLAIN_RE, text):
        return keyword(INTENT_CONFIRM_UNLOADED)
    if not found and _search(_LOADED_WEAK_RE, _LOADED_WEAK_PLAIN_RE, text):
        return keyword(INTENT_CONFIRM_LOADED)
    if found and _search(_CHANGE_RE, _CHANGE_PLAIN_RE, text):
        dest = _pick_destination(found, change=True)
        return replace(_station_result(INTENT_CHANGE_DESTINATION, None, dest, found, matches,
                                       candidates, asr_conf, confident, margin, min_asr_conf),
                       recipient=recipient)
    if _search(_BATTERY_RE, _BATTERY_PLAIN_RE, text):
        return keyword(INTENT_GET_BATTERY)
    # before stations ("về trạm sạc" docks), after cancel words ("hủy đi sạc" cancels)
    cancel = _search(_CANCEL_RE, _CANCEL_PLAIN_RE, text)
    if _search(_DOCK_RE, _DOCK_PLAIN_RE, text) and not cancel:
        return keyword(INTENT_GO_DOCK)
    if cancel or (not found and _search(_CANCEL_WEAK_RE, _CANCEL_WEAK_PLAIN_RE, text)):
        return keyword(INTENT_CANCEL)
    if not found and _search(_RESUME_RE, _RESUME_PLAIN_RE, text):
        return keyword(INTENT_RESUME)
    if _search(_STATUS_RE, _STATUS_PLAIN_RE, text):
        return keyword(INTENT_GET_STATUS)
    if not found:
        return ParseResult(INTENT_UNKNOWN, None, 0.0, False, candidates)

    dest = _pick_destination(found)
    source = _pick_source(found, dest)
    return replace(_station_result(INTENT_CREATE_DELIVERY, source, dest, found, matches,
                                   candidates, asr_conf, confident, margin, min_asr_conf),
                   recipient=recipient)


def _pick_destination(found, change=False):
    marked = [m for m in found if m.role == 'dest']
    if marked:
        return max(marked, key=lambda m: m.score)
    unmarked = [m for m in found if m.role is None]
    if change:
        pool = unmarked or found
        return max(pool, key=lambda m: m.start)  # "đổi từ B sang C": the later one
    if len(found) >= 2 and unmarked:
        # "trạm A trạm B": first is the source, last the destination. A station said
        # with "từ" is never the destination ("giao trạm B từ trạm A" -> B).
        pool = [m for m in found if m.role != 'source']
        return max(pool, key=lambda m: m.start)
    if unmarked:
        return max(unmarked, key=lambda m: m.score)
    return None  # only "từ trạm A": no destination given


def _pick_source(found, dest):
    others = [m for m in found if dest is None or m.id != dest.id]
    marked = [m for m in others if m.role == 'source']
    if marked:
        return max(marked, key=lambda m: m.score)
    if dest is not None and dest.role is None:
        earlier = [m for m in others if m.role is None and m.start < dest.start]
        if earlier:
            return min(earlier, key=lambda m: m.start)
    return None


def _station_result(intent, source, dest, found, matches, candidates, asr_conf,
                    confident, margin, min_asr_conf):
    used = {m.id for m in (source, dest) if m is not None}
    # a station said as "từ B" in "đổi từ B sang C" is not competing with C
    used |= {m.id for m in found if m.role == 'source'}
    rivals = [m.score for m in matches if m.id not in used]
    main = dest or source
    second = rivals[0] if rivals else 0.0
    needs_confirm = (
        dest is None                       # nobody said where to deliver
        or dest.weak                       # "giao tuyến C": probably "tới C", ask
        or main.score < confident
        or (source is not None and source.score < confident)
        or main.score - second < margin
        or asr_conf < min_asr_conf)
    return ParseResult(intent, dest.id if dest else None, main.score * asr_conf,
                       needs_confirm, candidates, source.id if source else None)
