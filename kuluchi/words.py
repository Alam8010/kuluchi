"""Small, instant judgements about words, made here instead of asking Claude.

What was said:   English or Urdu? was that "stop"? an "uh-huh"? a yes? half a sentence?
What to say:     cut Claude's reply into sentences and make them speakable.

The Urdu here is in Urdu letters, the way his ears write it.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from difflib import SequenceMatcher
from functools import cache
from itertools import groupby

from .urdu import common_words, is_urdu

# ---- what was said ----


def plain(text: str) -> str:
    """Lower case, no punctuation: "Okay, stop!" becomes "okay stop"."""
    text = text.lower().replace("’", "'").replace("'", "")
    text = re.sub("[\u064b-\u065f\u0670\u0640\u200b-\u200f]", "", text).translate(_SAME_LETTERS)
    return " ".join(re.sub(r"[^\w\s]|_", " ", text).split())


_SAME_LETTERS = str.maketrans("يىكهةۂأإؤ", "ییکہہہااو")  # Urdu words are sometimes stored with Arabic's letters


def _phrases(listed: str) -> set[str]:
    return {plain(phrase) for phrase in listed.split("|")}


_STOP = {
    "stop", "stop it", "stop that", "stop talking", "stop there", "stop now", "no stop", "stop stop",
    "stopped",
    "quiet", "be quiet", "silence", "hush", "shut up", "shush", "enough", "thats enough", "okay enough",
    "wait", "wait wait", "wait a second", "wait a minute", "hold on", "hang on", "one second", "one moment", "pause",
    "never mind", "nevermind", "cancel", "cancel that", "forget it", "forget that",
} | _phrases(
    "رکو|رک جاؤ|رکیں|رکیے|رک جائیں|رک جائیے|بس|پس|بس کرو|بس کریں|بس کر دو|بس کر|چپ|چپ کرو|چپ کریں|چپ ہو جاؤ|چپ ہو جائیں|چپ رہو|چپ کر جاؤ|"
    "خاموش|خاموش ہو جاؤ|خاموش ہو جائیں|خاموش رہو|ٹھہرو|ٹھرو|ٹھہریں|ٹھہر جاؤ|ٹھہر جائیں|ایک منٹ|ایک منٹ رکو|ایک منٹ رکیں|ایک سیکنڈ|رہنے دو|رہنے دیں|چھوڑو|"
    "چھوڑ دو|چھوڑیں|چھوڑو اسے|چھوڑو اس بات کو|بہت ہو گیا|کافی ہے|بس کافی ہے|مت بولو|بولنا بند کرو|بولنا بند کریں|بات بند کرو|اسٹاپ|سٹاپ|کینسل|کینسل کرو|کینسل کر دو"
)  # fmt: skip

_ACKNOWLEDGEMENTS = {
    "uh huh", "uhhuh", "mm hmm", "mmhmm", "mhm", "mm", "hmm", "hm", "ah", "oh", "aha", "ooh", "huh", "um", "uh",
    "yeah", "yes", "yep", "yup", "ok", "okay", "right", "sure", "alright", "all right", "true", "exactly",
    "cool", "nice", "great", "good", "wow", "awesome", "perfect", "interesting", "really", "indeed",
    "i see", "got it", "makes sense", "of course", "oh okay", "oh nice", "oh wow", "oh really", "oh i see", "haha",
} | _phrases(
    "جی|ہاں|جی ہاں|اچھا|ہمم|ہم|ہوں|ہمم ہمم|ٹھیک|ٹھیک ہے|صحیح|صحی|سہی|بالکل|واہ|زبردست|کمال|کمال ہے|خوب|بہت خوب|اوہ|اوہو|آہ|اوکے|رائٹ|ماشاءاللہ|ماشا اللہ|"
    "سبحان اللہ|کیا بات ہے|کیا بات|اچھا جی|سمجھ گیا|سمجھ گئی|پھر|یس|یا|ہاہا"
)  # fmt: skip

_WHOLE_ANSWERS = {
    "yes", "no", "yeah", "yep", "yup", "nope", "nah", "sure", "okay", "ok", "correct", "right", "exactly",
    "please", "please do", "yes please", "no thanks", "no thank you", "thanks", "thank you", "go ahead", "do it",
    "go on", "carry on", "keep going", "continue",
    "of course", "not really", "not now", "maybe", "hello", "hi", "hey", "bye", "goodbye", "good night",
    "good morning",
} | _phrases(
    "جی|ہاں|جی ہاں|ہاں جی|نہیں|جی نہیں|نہ|بالکل|بالکل نہیں|ٹھیک ہے|ٹھیک|اچھا|صحیح|صحی|سہی|ضرور|شاید|ابھی نہیں|بعد میں|پتہ نہیں|معلوم نہیں|کر دو|کر دیں|کرو|کریں|ہاں کر دو|"
    "ہاں کر دیں|جی کر دیں|مت کرو|شکریہ|بہت شکریہ|بہت بہت شکریہ|مہربانی|سلام|السلام علیکم|وعلیکم السلام|ہیلو|خدا حافظ|اللہ حافظ|شب بخیر|صبح بخیر|اوکے|کچھ نہیں|کوئی نہیں"
)  # fmt: skip

_YES = re.compile(
    r"^(?:(?:oh|well|um|uh|okay|ok|so)\s)*"
    r"(?:yes|yeah|yep|yup|ya|sure|ok|okay|alright|all right|go ahead|go for it|do it|please do|confirm|confirmed|"
    r"absolutely|definitely|of course|correct|thats right|thats fine|sounds good|i am sure|im sure)\b"
)
_URDU_YES = re.compile(
    r"^(?:(?:اچھا|تو|اوہ|ہمم|چلو|چلیں) )*"
    r"(?:جی|ہاں|بالکل|ٹھیک|ضرور|یقینا|بے شک|درست|صحیح|صحی|اوکے|یس|کر دو|کر دیں|کر دیجیے|کر دیجئے|کرو|کریں|کیجیے|ہو جائے)\b"
)
_NO = re.compile(
    r"\b(?:no|nope|nah|not|dont|do not|wait|stop|cancel|never|hold on|later|isnt|wasnt|didnt|"
    r"نہیں|نہ|مت|رکو|رک|رکیں|رکیے|ٹھہرو|ٹھرو|ٹھہریں|ٹھہر|بس|چھوڑو|چھوڑ|چھوڑیں|رہنے|بعد میں|کینسل|اسٹاپ|سٹاپ|منع|نو|"
    r"nahin?|ruko)\b"  # how the English recogniser writes Urdu's "no" and "stop"
)
# "Yes, but save my work first", "Yes, in ten minutes": not a yes to doing it now.
_NOT_YET = re.compile(
    r"\b(?:but|unless|until|first|before|after|minutes?|hours?|tonight|tomorrow|لیکن|مگر|پہلے|بعد|منٹ|گھنٹے|گھنٹہ|گھنٹوں|کل|شام|رات)\b"
)
_QUESTION = re.compile(
    r"\b(?:what|whats|which|why|how|when|whens|where|wheres|who|whos|whose|"
    r"کیا|کیوں|کون|کونسا|کونسی|کس|کن|کب|کہاں|کدھر|کیسے|کیسا|کیسی|کتنا|کتنی|کتنے)\b"
)

_PARDON = {
    "what", "what was that", "what did you say", "what is it", "pardon", "pardon me", "come again", "say again", "say that again", "repeat that",
    "can you say that again", "could you say that again", "can you repeat that", "could you repeat that",
} | _phrases(
    "کیا|کیا کہا|کیا کہا آپ نے|کیا کہا تم نے|آپ نے کیا کہا|تم نے کیا کہا|کیا بولا|دوبارہ کہو|دوبارہ کہیں|دوبارہ بولو|دوبارہ بولیں|دوبارہ بتاؤ|دوبارہ بتائیں|پھر سے کہو|پھر سے کہیں|پھر سے بولو|پھر سے بولیں"
)  # fmt: skip

# A sentence that ends on one of these has usually only paused for thought.
_UNFINISHED = set(
    "and or but because the a an to of my your our their if um uh er erm with than im its lets gonna wanna "
    "whose every some any between into about at".split()
)
_TO_BE_CONTINUED = re.compile(
    r"\b(?:remind \w+|want|need|have|going|like|trying|supposed) too$|"  # "to", misheard
    r"(?:^| )(?:اور|کہ|لیکن|مگر|بلکہ|یا|اگر|کیونکہ|چونکہ|تاکہ|جب|جو|کا|کے|نے|میرا|میری|میرے|اپنا|اپنی|اپنے|ایک|یعنی|ام|امم|اہ)$|"
    r"(?<!رات)(?<!صبح)(?<!شام)(?<!دوپہر)(?<!پیر)(?<!منگل)(?<!بدھ)(?<!جمعرات)(?<!جمعے)(?<!ہفتے)(?<!اتوار)(?<!کل) کو$"  # "tell him"
)

# What he is called: "Hey Kuluchi" or "Hey Chicken". No recogniser knows the word Kuluchi, so each time it is written a
# little differently: "Colucci", "Koluchi", "Coluchie", or in one piece with the "hey" as "Heikaluchi" and "Eggluchi".
_KULUCHI = re.compile(
    r"(?:h?e[iyg]|he|hay|hi)?[kcgq](?:[aeiouh]+l+[aeiou]*|l+[uo]+)(?:tch|ch|cc|c(?=[iy])|sh)[iye]{1,2}s?|"
    r"(?:[بہھ]*[ےی]?)?[کقگ][وا]?ل+و[چشج][یےہا]?"
)
_CHICKEN = re.compile(r"(?:chi[ck]+[aei]?ns?|chicking?|che[ck]+en|چی?کی?ن)")
_HEY_CHICKEN = re.compile(r"(?:h?ey|hay|hi|ہ[ےی]?)(?:chi[ck]+[aei]?n|چی?کی?ن)")
_HEY = {"hey", "hay", "hi", "hei", "ey", "hello", "ok", "okay", "yo"} | set(plain("ہے ہی ہائے ہیلو اے او ارے").split())
_BEFORE_THE_NAME = _HEY | {"a", "and", "so"} | set(plain("ہےی ہیی اچھا اور تو سنو جی").split())
_EMPTY_WORDS = {"kuluchi", "chicken", "hey", "please", "just", "now"} | set(plain("پلیز ذرا زرا اب یار بھائی ارے مہربانی چکن").split())


def _bare(text: str) -> str:
    """`plain`, without repeated words and those that don't change what is being asked."""
    words = [w for w in plain(text).split() if w not in _EMPTY_WORDS and not _KULUCHI.fullmatch(w)]
    return " ".join(w for w, _ in groupby(words))


def is_stop(text: str) -> bool:
    bare = _bare(text)
    return bare in _STOP or re.sub("^(?:okay|ok|اچھا|اوکے|او|نہیں|جی|ٹھیک ہے) ", "", bare).removesuffix(" جی") in _STOP


def is_acknowledgement(text: str) -> bool:
    """An "uh-huh" or "right": listening noises that aren't meant to interrupt."""
    said = plain(text)
    return said in _ACKNOWLEDGEMENTS or all(w in _ACKNOWLEDGEMENTS for w in said.replace("ٹھیک ہے", "ٹھیک").split())


def is_yes(text: str, other: str = "") -> bool:
    """A clear yes. Anything mixed or uncertain counts as no, and so does a no that only the `other` recogniser heard."""
    said = _bare(text) or plain(text)
    asking = {"?", "؟"} & set(text) or is_urdu(text) and "?" in other and " " not in said  # "جی؟" means "Pardon?"
    unclear = asking or any(doubt.search(said) for doubt in (_QUESTION, _NO, _NOT_YET)) or has_a_no(other)
    return bool(_YES.match(said) or _URDU_YES.match(said)) and not unclear and len(said.split()) <= 10


def is_pardon(text: str) -> bool:
    """"Sorry?" or "What did you say?": they want to hear it again."""
    said = re.sub("^(?:sorry|excuse me|سوری|معاف کیجیے|معاف کیجئے) ", "", _bare(text))
    asking = bool({"?", "؟"} & set(text))
    return said in _PARDON or asking and (said in {"sorry", "excuse me"} or is_acknowledgement(text))


def has_a_no(text: str) -> bool:
    return bool(_NO.search(plain(text)))


def is_whole_answer(text: str) -> bool:
    return _bare(text) in _WHOLE_ANSWERS or is_stop(text)


def is_follow_up(text: str) -> bool:
    """A short question that leans on the last one, like "And tomorrow?". These often don't sound finished."""
    said = plain(text)
    leans = re.match(r"(?:and|or|(?:and )?(?:what|how) about|اور|یا|پھر) \w", said)
    return bool(leans) and len(said.split()) <= 5 and not trails_off(text)


def trails_off(text: str) -> bool:
    """True for "Remind me to..." or "I was thinking, um,": more is probably coming."""
    text = text.strip()
    if not text or text.endswith(("?", "!", "؟")):
        return False
    if text.endswith(("-", "–", "—", "...", "…")):
        return True
    said = plain(text)
    return (said.split() or [""])[-1] in _UNFINISHED or bool(_TO_BE_CONTINUED.search(said))


@dataclass(frozen=True)
class Hearing:
    """What was said, from the recogniser of the right language, and what the other one made of it."""

    text: str
    urdu: bool = False
    other: str = ""
    close_call: bool = False  # it could have been the other language after all


_MORE_URDU = set(plain("""
    کھولو کھولیں رکو روکو سنو سناؤ بتاؤ بتائیں بولو لگاؤ چلاؤ دکھاؤ ڈھونڈو ڈھونڈ لکھو بھیجو بڑھاؤ گھٹاؤ دلاؤ دلانا ہٹاؤ اٹھاؤ نکالو کونسا کونسی
""").split())  # fmt: skip
# English words that are at home in Urdu too. They say nothing about the language.
_SHARED = set(plain("""
    آن آف آؤٹ آفس آئی اپریل اپیل اگست اسٹار سٹار اسکرین سکرین اسکول سکول اکتوبر اکٹوبر انٹرنیٹ انٹرویو انچ ای ایپ ایجنسی ایجنٹ ایم انجینئر بجٹ بٹن بک بم بی بینک بیٹری پارٹی پارک
    پلیز پولیس پی پیج ٹرک ٹرین ٹکٹ ٹن ٹویٹ ٹی ٹیکس ٹیم ٹائم ٹائمر جج جنرل جنوری جولائی جون چیک دا دسمبر دی ڈالر ڈاکٹر ڈاؤن ڈگری ڈی ریڈیو ریٹ ریل روڈ روم سائٹ سائیکل ستمبر سرچ سسٹم
    سی سیٹ سینٹر سینما فروری فلم فلموں فوٹو فون فائل فولڈر فیس کار کارڈ کالج کالیج کپ کرکٹ کلاس کلب کلومیٹر کمپنی کمپیوٹر کمیٹی کمینٹ کورٹ کوچ کوٹ کیمرہ کیمرے کینسر گوگل گیس گیم
    لائن لسٹ لوڈ لیپ مارچ ماسٹر مشین ممی منٹ موبائل میچ میسج میل میٹرو نمبر نوٹ نومبر نیٹ نیوز ہاکی ہوٹل ہیرو ورک ون ونڈو وی ویب ویڈیو یوٹیوب یونیورسٹی
""").split())  # fmt: skip


@cache
def _urdu_words() -> set[str]:
    return {plain(word) for word in common_words()} | _MORE_URDU


def which_language(english: str, sure: float, urdu: str, lately_urdu: bool = False) -> Hearing:
    """Each recogniser writes everything down in its own language. Which of them understood it?

    `sure` is how certain the English one is, and `lately_urdu` which language was spoken last.
    """
    in_english, in_urdu = Hearing(english, False, urdu), Hearing(urdu, True, english)
    if not is_urdu(urdu):
        return in_english
    known_urdu = _says_it_all(urdu, english)
    real_words = sum(len(set(word)) > 1 and word not in _NOISES for word in plain(urdu).split())
    if not english and real_words < (1 if known_urdu else 2):
        return Hearing("")  # to the Urdu one, silence and knocks sound like words: "ک ک ہے"
    if {_bare(english), _bare(urdu)} <= _NO_LANGUAGE:
        return in_urdu if lately_urdu else in_english
    if english and plain(urdu) in _BORROWED:
        return in_english
    if _says_it_all(english, urdu) and sure > -0.5 and _bare(english) != "huh":  # which is what it makes of ہاں
        return in_english
    if known_urdu:
        return in_urdu
    # English speech is mostly written down as English by both, and otherwise seldom becomes real Urdu words.
    telling = [word for word in plain(without_name(urdu, other=english)[0] or urdu).split() if word not in _SHARED]
    share = sum(word in _urdu_words() for word in telling) / max(1, len(telling))
    score = share + 2 * min(-sure, 0.5)
    if share > 0.35 and score > 0.6:
        return in_urdu
    return replace(in_english, close_call=score > 0.35)


_NOISES = set(plain("ہے ہیں ہوں ہو ہوہو او اوہ آہ اہ ہا ہاہا ہم ہمم ام اں").split())
_NO_LANGUAGE = {"", "hmm", "hm", "hum", "mm", "mmm", "mm hmm", "mhm", "mmhmm", "uh huh", "um", "uh", "ah", "oh"} | _phrases(
    "ہم|ہمم|ہوں|او|اوہ|آہ|ام|امم"
)  # sounds that are the same in both, and just his name
_BORROWED = _phrases("یس|نو|ناو|یا|اوکے|رائٹ|اسٹاپ|سٹاپ|کینسل|ہیلو|تھینکس")  # English, though the Urdu recogniser knows them too


def _says_it_all(text: str, other: str) -> bool:
    """Is it one of the short phrases above? Not if the other recogniser heard much more than that."""
    known = any(said in phrases for said in (_bare(text), plain(text)) for phrases in (_STOP, _ACKNOWLEDGEMENTS, _WHOLE_ANSWERS))
    return known and len(other.split()) <= len(text.split()) + 2


def _name_in(words: list[str], within: int = 12) -> tuple[int, int] | None:
    """Where his name is among the words: from which one up to which one. A "hey" in front of it isn't part of it."""
    for i, word in enumerate(words[:within]):
        if _KULUCHI.fullmatch(word) or _HEY_CHICKEN.fullmatch(word):
            return i, i + 1
        # Without a "hey" it is just a chicken. The Urdu one can also mean "is", unless it comes first: "یہ ہے چکن".
        if _CHICKEN.fullmatch(word) and i and words[i - 1] in _HEY and (i == 1 or words[i - 1] != "ہے"):
            return i, i + 1
        joined = word + "".join(words[i + 1 : i + 2])  # "Kulu Chi"
        if word != joined and words[i + 1].startswith(("ch", "چ")) and _KULUCHI.fullmatch(joined):
            return i, i + 2
    return None


def calls_him(text: str) -> bool:
    """Did somebody say "Hey Kuluchi" or "Hey Chicken"? It has to come at the beginning, and "Hey" may only be missing before Kuluchi."""
    said = plain(text).split()
    return _name_in(said, within=4) is not None or len(said) == 1 and bool(_CHICKEN.fullmatch(said[0]))  # the "hey" may get lost


def may_be_hey(text: str) -> bool:
    """It began like "Hey", or couldn't be read at all: worth listening more closely."""
    return not plain(text) or bool(re.match(r"(?:h?[ae][iyg]|he|hi|ha|a|hello|ok|okay)", plain(text)))


def only_hey(text: str) -> bool:
    said = plain(text).split()
    return bool(said) and all(word in _HEY for word in said)


def without_name(text: str, already_talking: bool = False, other: str = "") -> tuple[str, bool]:
    """Takes "Hey Kuluchi" or "Hey Chicken" off the front. Also says whether the name was really there.

    Anything before the name is dropped, except mid-conversation, where
    "Thanks, Kuluchi" should stay whole. If it isn't there, the `other`
    recogniser may have caught it.
    """
    found = [w for w in re.finditer(r"[^\s,.!?;:،۔؟]+", text) if plain(w.group())]
    words = [plain(w.group()).replace(" ", "") for w in found]
    if place := _name_in(words):
        if already_talking and not set(words[: place[0]]) <= _BEFORE_THE_NAME:
            return text, True
        return text[found[place[1] - 1].end() :].lstrip(" ,.!?;:-–—،۔؟"), True
    if other and not already_talking:
        rest, there = without_name(other)
        if there:  # it takes up as many words in both
            count = len(other.split()) - len(rest.split())
            return " ".join(text.split()[count:]), True
    return text, False


# ---- staying awake, and going to sleep ----

_BEDTIME = {
    "sleep", "go to sleep", "go back to sleep", "you can sleep", "you can go to sleep", "you can go back to sleep", "you may sleep",
    "you may go to sleep", "time to sleep", "time for bed", "go to bed", "good night", "goodnight", "bye", "bye bye", "goodbye", "good bye",
} | _phrases(
    "سو جاؤ|سو جائیں|سو جائیے|سوجاؤ|سوجائیں|سو جا|سونے جاؤ|تم سو جاؤ|آپ سو جائیں|آپ سو جائیے|تم سو سکتے ہو|آپ سو سکتے ہیں|شب بخیر|خدا حافظ|خداحافظ|اللہ حافظ|گڈ نائٹ"
)
_STAY_AWAKE = re.compile(
    r"\b(?:(?:stay|keep|remain|be) (?:yourself |listening and |on and )?awake|(?:stay|keep) (?:on )?listening|"
    r"(?:dont|do not|never) (?:go (?:back )?to |fall a|you )?sleep|stay up)\b|"
    r"جاگتے (?:رہ|رہو|رہیں|رہیے|رہنا)|جاگ(?:تی|تا) رہ|(?:سونا|سو جانا|سوجانا) (?:مت|نہیں)|(?:مت|نہ|نہیں) سو(?:نا|و|ئیں|جانا| جانا)?(?: |$)"
)
_ABOUT_BED = re.compile(r"\b(?:sleep|asleep|rest|nap|bed|bye|goodbye|good ?night)\b|سو جا|سوجا|سو سکت|نیند|آرام کر|حافظ|بخیر|نائٹ|بائے")
_NOT_HIM = re.compile(r"\b(?:me|us|him|her|them|baby|kids?|pc|computer|laptop|screen|display|monitor|i|he|she|we|they|why|how|people)\b|کمپیوٹر|سکرین|اسکرین|لیپ|مجھے")
_COUNT = {
    word: number for number, words in {
        1: "a an one ایک", 2: "two couple دو", 3: "three تین", 4: "four چار", 5: "five پانچ", 6: "six چھ چھے", 7: "seven سات", 8: "eight آٹھ",
        9: "nine نو", 10: "ten دس", 11: "eleven گیارہ", 12: "twelve بارہ", 15: "fifteen پندرہ", 20: "twenty بیس", 25: "پچیس", 30: "thirty تیس",
        40: "forty چالیس", 45: "پینتالیس", 50: "fifty پچاس", 60: "sixty ساٹھ", 90: "ninety نوے", 0.5: "half آدھا آدھے", 1.5: "ڈیڑھ", 2.5: "ڈھائی",
    }.items() for word in plain(words).split()
}  # fmt: skip
_UNIT = re.compile(r"(second|سیکنڈ|سیکنڑ)|(minute|min\b|منٹ)|(hour|گھنٹ)")
FOREVER = float("inf")


def is_bedtime(text: str) -> bool:
    """He is to go to sleep now. (He himself, not the PC.)"""
    bare = re.sub("^(?:okay|ok|alright|all right|thanks|thank you|اچھا|اوکے|ٹھیک ہے|شکریہ) ", "", _bare(text))
    return bare in _BEDTIME


def may_mean_bedtime(text: str) -> bool:
    """Is there anything in it about going to sleep, or a goodbye?"""
    return bool(_ABOUT_BED.search(plain(text)))


def stay_awake(text: str) -> float | None:
    """For how many minutes he was asked to stay awake; FOREVER means until they tell him to sleep. None if it wasn't about that."""
    said = plain(text)
    asked = _STAY_AWAKE.search(said)
    if not asked or len(said.split()) > 20 or _NOT_HIM.search(said[: asked.end()]) or text.strip().endswith(("?", "؟")) and not re.match(
        r"(?:hey \w+ )?(?:can|could|will|would) you|کیا", said
    ):
        return None
    return _minutes(said) or FOREVER


def _minutes(said: str) -> float:
    """ "an hour and a half" is 90. 0 if no length of time is mentioned."""
    total, number, unit = 0.0, 0.0, 0.0
    words = said.split()
    for i, word in enumerate(words):
        if match := _UNIT.match(word):
            unit = 1 / 60 if match[1] else 1 if match[2] else 60
            total += (number or 1) * unit
            number = 0.0
        elif re.fullmatch(r"\d+(?:\.\d+)?", word):
            number = float(word)
        elif word in _COUNT:
            count = _COUNT[word]
            if word in {"half", *plain("آدھا آدھے").split()} and unit and words[i - 1] in {"a", "and"}:
                total += unit / 2  # "two hours and a half"
            elif word in {"a", "an"}:
                number = number or 1
            else:  # "twenty five", and "half an hour"
                number = number + count if number >= 20 and count < 10 else count
        elif word == "few":
            number = 3
    return total


def is_echo(heard: str, spoken: str) -> bool:
    """Did the microphone just pick up Kuluchi's own voice?"""
    ears = plain(heard).split()
    mouth = plain(spoken).split()[-len(ears) - 6 :]  # an echo can only be of what he has just said
    if len(ears) == 1 and ears[0] in mouth[-4:]:
        return True
    if any(word not in mouth for word in _QUESTION.findall(plain(heard))):
        return False  # "Which village?"
    # He pauses as soon as he notices something, so an echo may begin and end in the middle of a word. Letters show it best.
    letters = "".join(ears)
    if 5 <= len(letters) <= 200 and _found_in(letters, "".join(mouth)) >= 0.6 + 1 / len(letters):
        return True
    # The English words in his Urdu, like "laptop", are written down as لیپ ٹاپ. Those only sound alike.
    sounds = "".join(map(_sounds, ears))
    if is_urdu(heard) and 4 <= len(sounds) <= 100 and _found_in(sounds, "".join(map(_sounds, mouth))) > 0.83:
        return True
    same = sum(b.size for b in SequenceMatcher(None, ears, mouth, autojunk=False).get_matching_blocks())
    return len(ears) >= 4 and same / len(ears) >= 0.7  # "twenty" is written down as 20


def _found_in(part: str, whole: str) -> float:
    """How much of `part` is somewhere in `whole`: 1 is all of it, and each letter that is wrong counts against it."""
    wrong = [0] * (len(whole) + 1)  # so far, if `part` ends at this place in `whole`
    for i, letter in enumerate(part, 1):
        before, wrong[0] = wrong[0], i
        for j, other in enumerate(whole, 1):
            before, wrong[j] = wrong[j], min(before + (letter != other), wrong[j] + 1, wrong[j - 1] + 1)
    return 1 - min(wrong) / len(part)


_SOUNDS = str.maketrans({
    letter: sound
    for letters, sound in (
        ("ب", "b"), ("پ", "p"), ("تٹط", "t"), ("دڈ", "d"), ("کقخ", "k"), ("گغ", "g"), ("ج", "j"), ("چ", "C"), ("ف", "f"), ("سشصثزژذضظ", "s"),
        ("ل", "l"), ("م", "m"), ("نں", "n"), ("رڑ", "r"), ("ہھح", "h"), ("وw", "v"), ("ی", "y"), ("اآعئےء", ""),
    )
    for letter in letters
})  # fmt: skip


def _sounds(word: str) -> str:
    """The consonants of a word, whichever letters it is written in: "battery" and بیٹری are both "btr"."""
    for letters, sound in (("igh", "i"), ("ph", "f"), ("[ts]ion", "sn"), ("ch(?=[rl])", "k"), ("t?ch", "C"), ("c(?=[eiy])", "s"), ("ck|c|q", "k"),
                           ("g(?=[eiy])", "j"), ("x", "ks"), ("z", "s")):  # fmt: skip
        word = re.sub(letters, sound, word)
    word = re.sub("(?<!^)[hvy]|[aeiou]", "", word.translate(_SOUNDS))
    return re.sub(r"(.)\1", r"\1", word)


def likeness(wanted: str, choice: str) -> float:
    """How well a spoken name fits: 3 is the same, about 2 if all its words are there, and below 1 only looks like it."""
    wanted, choice = plain(wanted), plain(choice)
    if wanted == choice:
        return 3
    if wanted and set(wanted.split()) <= set(choice.split()):
        return 2 - len(choice) / 1000
    return SequenceMatcher(None, wanted, choice).ratio()


# ---- what to say ----

_TITLES = {"mr.", "mrs.", "ms.", "dr.", "prof.", "st.", "vs.", "e.g.", "i.e.", "approx.", "no.", "fig."}
_MAYBE_ENDS = {"a.m.", "p.m.", "etc.", "u.s.", "u.k.", "inc.", "ltd.", "co.", "jr.", "sr."}
_SENTENCE_END = re.compile(r"[.!?…।۔؟]+[\"'”’)\]]*\s+")
_CLAUSE_END = re.compile(r"(?:[,;:،؛]|\s[-–—]|—)\s+")


class Sentences:
    """Cuts Claude's reply into pieces to say, while it is still being written.

    The first piece comes as early as sounds natural, so that Kuluchi starts talking quickly. After that it depends on
    how much time there is before he would fall silent. With plenty, sentences stay whole and short ones are joined up,
    which sounds best. With little, pieces are shorter.
    """

    SHORT = 40  # sentences shorter than this are joined up, if there is time
    EARLY = 45  # sentences longer than this may be cut at a comma
    LONG = 160  # and these always are
    CLAUSE = 15  # the least to say before a comma

    def __init__(self) -> None:
        self._text = ""
        self._complete = False

    def add(self, text: str | None) -> None:
        """Takes more of the reply, or None when that was all."""
        self._complete = self._complete or text is None
        self._text += "\n" if text is None else text

    @property
    def done(self) -> bool:
        return self._complete and not self._text.strip()

    def next(self, room: float) -> str:
        """The next piece, or "" to wait for more text. `room` is how many letters there is time to prepare."""
        self._text = self._text.lstrip()
        cut = self._cut(room)
        piece, self._text = self._text[:cut].strip(), self._text[cut:]
        return piece

    def _cut(self, room: float) -> int:
        text, new_line, _ = self._text.partition("\n")
        ends = self._sentence_ends(text) + ([len(text) + 1] if new_line else [])
        limit = min(max(room, self.EARLY), self.LONG)
        fitting = [end for end in ends if end <= limit]
        if fitting:
            if room <= 0:
                return fitting[0]
            if whole := [end for end in fitting if end >= self.SHORT]:
                return whole[0]
            if room < self.LONG or new_line:
                return fitting[-1]
        if len(text) > limit:
            commas = [m.end() for m in _CLAUSE_END.finditer(text) if m.end() >= self.CLAUSE]
            if within := [comma for comma in commas if comma <= limit]:
                return within[0] if room <= 0 else within[-1]
            return min([*commas, *ends], default=0)
        return 0

    @staticmethod
    def _sentence_ends(text: str) -> list[int]:
        ends = []
        for match in _SENTENCE_END.finditer(text):
            last_word = text[: match.start() + 1].split()[-1].lower().lstrip("\"'“‘([")
            if last_word in _TITLES or re.fullmatch(r"[a-hj-z]\.|\d+\.", last_word):
                continue
            if last_word in _MAYBE_ENDS and not text[match.end() : match.end() + 1].isupper():
                continue
            ends.append(match.end())
        return ends


_CURRENCIES = {
    "$": ("dollar", "cent"), "£": ("pound", "penny"), "€": ("euro", "cent"),
    "₹": ("rupee", ""), "Rs": ("rupee", ""), "PKR": ("rupee", ""),
}  # fmt: skip
_URDU_CURRENCIES = {"dollar": "डॉलर", "pound": "पाउंड", "euro": "यूरो", "rupee": "रुपये"}
_MONEY = re.compile(
    r"(\$|£|€|₹|\bRs\.?|\bPKR)\s?(\d[\d,]*)(?:\.(\d+))?(\s(?:thousand|million|billion|trillion|lakh|crore))?"
)


_SYMBOLS = (
    ("°C", " degrees Celsius", " डिग्री"), ("°F", " degrees Fahrenheit", " डिग्री Fahrenheit"), ("°", " degrees", " डिग्री"),
    ("&", " and ", " और "), ("%", " percent", " फ़ीसद"), (" = ", " equals ", " बराबर "), (" + ", " plus ", " जमा "),
)  # fmt: skip


def _money_in_words(match: re.Match[str]) -> str:
    """$24.50 becomes "24 dollars and 50 cents"; voices stumble over the symbols."""
    unit, small = _CURRENCIES[match[1].rstrip(".")]
    whole, part, scale = match[2], match[3], match[4]
    if scale or (part and (len(part) != 2 or not small)):
        return f"{whole}{f'.{part}' if part else ''}{scale or ''} {unit}s"
    amount = f"{whole} {unit}{'' if whole == '1' else 's'}"
    if part and int(part):
        change = small if int(part) == 1 else "pence" if small == "penny" else f"{small}s"
        amount += f" and {int(part)} {change}"
    return amount


def _money_in_urdu(match: re.Match[str]) -> str:
    unit, _ = _CURRENCIES[match[1].rstrip(".")]
    return f"{match[2]}{f'.{match[3]}' if match[3] else ''}{match[4] or ''} {_URDU_CURRENCIES[unit]}"


def speakable(text: str) -> str:
    """Removes what a voice can't say. Claude is asked to write for the ear; this is the safety net."""
    text = _MONEY.sub(_money_in_urdu if is_urdu(text) else _money_in_words, text)
    text = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", text)  # [text](link)
    text = re.sub(r"https?://(?:www\.)?([^/\s)>\]]+)[^\s)>\]]*", r"\1", text)  # just the site's name
    text = re.sub(r"(?m)^\s*(?:#{1,6}|[-*•]|\d+[.)])\s+", "", text)  # headings and bullets
    text = re.sub(r"[*`~]+|(?<!\w)_+|_+(?!\w)", "", text)
    text = re.sub(r"\s*[—–]\s+|\s+[—–]\s*|—", ", ", text)
    for symbol, english, urdu in _SYMBOLS:
        text = text.replace(symbol, urdu if is_urdu(text) else english)
    text = "".join(c for c in text if unicodedata.category(c) not in {"So", "Sk", "Cs", "Co", "Cn", "Cf"})
    text = re.sub(r"\s+", " ", text).strip()
    return text if re.search(r"\w", text) else ""
