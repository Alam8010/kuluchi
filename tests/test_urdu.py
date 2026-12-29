"""The same quick judgements in Urdu, and Urdu's two kinds of letters. No models or sound needed."""

import contextlib
import os
import re
from collections import deque
from datetime import datetime, timedelta

import numpy as np
import pytest

from kuluchi import hearing_urdu, phrases, urdu, words
from kuluchi.claude import Claude
from kuluchi.config import Settings
from kuluchi.approval import NeedsYes
from kuluchi.pc import PC
from kuluchi.speech import goes_up
from kuluchi.words import Hearing

# ---- what was said ----


@pytest.mark.parametrize("text", ["رکو", "جاروس رکو", "رکو رکو رکو", "نہیں رکو", "اچھا بس", "بس کرو یار", "چپ ہو جاؤ", "ایک منٹ", "رہنے دیں", "بہت ہو گیا"])
def test_stop(text):
    assert words.is_stop(text)


@pytest.mark.parametrize("text", ["گانا بند کرو", "آواز بند کرو", "بس کا ٹکٹ کتنے کا ہے", "ایک منٹ بعد یاد دلانا", "رکشہ کہاں ملے گا", "بس اسٹاپ کہاں ہے"])
def test_not_stop(text):
    assert not words.is_stop(text)


@pytest.mark.parametrize("text", ["ہاں", "جی جی", "اچھا", "ہاں ٹھیک ہے", "ہمم", "اوہ اچھا", "ماشاءاللہ", "سمجھ گیا"])
def test_acknowledgement(text):
    assert words.is_acknowledgement(text)


@pytest.mark.parametrize("text", ["ہاں لیکن کل کا کیا", "اچھا اب کروم کھولو", "ٹھیک ہے اور موسم کیسا ہے"])
def test_not_acknowledgement(text):
    assert not words.is_acknowledgement(text)


@pytest.mark.parametrize("text", ["جی", "ہاں", "جی ہاں", "ہاں ہاں کر دو", "ٹھیک ہے کر دیں", "جی بالکل", "جاروس ہاں", "کر دیجیے", "اچھا ٹھیک ہے"])
def test_yes(text):
    assert words.is_yes(text)


@pytest.mark.parametrize(
    "text",
    ["نہیں", "جی نہیں", "ہاں لیکن ابھی نہیں", "اچھا رکو", "ہاں مگر بعد میں", "مت کرو", "رہنے دو", "اچھا", "کیوں نہیں", "کل موسم کیسا ہو گا", "ہاں بس", "ہاں لیکن", "جی دس منٹ بعد", "ہاں پہلے فائل سیو کر لو",
     "ہاں میں اسے بتا رہا تھا کہ ہم نے اتوار کو بازار میں کیا دیکھا تھا"],
)  # fmt: skip
def test_not_yes(text):
    assert not words.is_yes(text)


@pytest.mark.parametrize("text", ["مجھے یاد دلانا کہ", "میں کل صبح لاہور اور", "یہ میرے بھائی کے", "امی کو", "میں سوچ رہا تھا کہ ام"])
def test_trails_off(text):
    assert words.trails_off(text)


@pytest.mark.parametrize("text", ["پانچ منٹ بعد مجھے یاد دلانا", "کل موسم کیسا رہے گا", "کل رات کو", "اس نے مجھ سے بات کی", "تم کون ہو"])
def test_finished(text):
    assert not words.trails_off(text)


def test_follow_up():
    assert words.is_follow_up("اور کل") and words.is_follow_up("اور لاہور میں")
    assert not words.is_follow_up("اور") and not words.is_follow_up("کل اور پرسوں موسم کیسا رہے گا")


# ---- which language was it? ----


@pytest.mark.parametrize(
    ("english", "sure", "in_urdu", "is_urdu"),
    [
        ("What's the weather like tomorrow?", -0.05, "واٹس دا ویدر لائک ٹومارو", False),
        ("Kal mosam kesa rahega?", -0.4, "کل موسم کیسا رہے گا", True),
        ("Stop.", -0.1, "اسٹاپ", False),
        ("Rucco.", -0.46, "رکو", True),
        ("Yes.", -0.05, "یس", False),
        ("G.", -0.36, "جی", True),
        ("Thank you.", -0.1, "تھینک یو", False),
        ("Shukriya", -0.04, "شکریہ", True),
        ("Yeah.", -1.2, "میرے لیے یہ بڑی بات ہے", True),  # it only caught one sound of it
        ("", -1.0, "کل ہم دیکھیں گے کہ کیا ہوتا ہے", True),
        ("", -1.0, "جی", True),
        ("Bus", -0.32, "پس", True),
        ("Huh.", -0.13, "ہاں", True),
        ("Sure.", -0.09, "اچھا", False),
        ("Go on.", -0.01, "کون", False),
        ("Gana Roko", -0.19, "گانا روکو", True),
        ("Screen key brightness.", -0.04, "اسکرین کی برائٹنس بڑھا دو", True),
        ("Hey Jarvis, YouTube Lagado.", -0.03, "ہی جاروس یوٹیوب لگا دو", True),
        ("Hey Jarvis, put on YouTube.", -0.01, "ہے جاویس پٹ آن یوٹیوب", False),
        ("Lock the laptop.", -0.01, "مات تو ماب تھا", False),
        ("How old is Ashra Tutinam?", -0.29, "اورڈزاشرا دودی نا۔", False),
    ],
)
def test_which_language(english, sure, in_urdu, is_urdu):
    heard = words.which_language(english, sure, in_urdu)
    assert (heard.urdu, heard.text, heard.other) == ((True, in_urdu, english) if is_urdu else (False, english, in_urdu))


@pytest.mark.parametrize("sounds_like", ["ہے", "ک ک  ہے", "ک کک  ک ک ک  ہے", "ہوں", "ہوہو", "او", "آہ", ""])
def test_noises_are_not_urdu(sounds_like):
    assert words.which_language("", -1.0, sounds_like, lately_urdu=True) == Hearing("")


@pytest.mark.parametrize(("english", "in_urdu"), [("Hmm.", "ہم"), ("Mm-hmm.", "ہوں ہوں"), ("Hey Jarvis.", "ہجارویس")])
def test_sounds_without_a_language_change_nothing(english, in_urdu):
    assert words.which_language(english, -0.1, in_urdu, lately_urdu=True).urdu
    assert not words.which_language(english, -0.1, in_urdu, lately_urdu=False).urdu


def test_a_close_call_is_marked():
    assert words.which_language("Mere led screen tight.", -0.2, "میڈ لیڈ سکرین ٹائٹ").close_call
    assert not words.which_language("Open my downloads folder.", -0.03, "اوپن مائی ڈاؤن لوڈز فولڈر").close_call


# ---- his name, and his own voice ----


@pytest.mark.parametrize(
    ("text", "rest"),
    [
        ("ہے جاروس کل موسم کیسا رہے گا", "کل موسم کیسا رہے گا"),
        ("ہجارویس بیٹری کتنی ہے", "بیٹری کتنی ہے"),
        ("جاویس، سنو", "سنو"),
        ("ہے جار بس کیا حال ہے", "کیا حال ہے"),
        ("ہے جاروس", ""),
    ],
)
def test_name_when_woken(text, rest):
    assert words.without_name(text) == (rest, True)


@pytest.mark.parametrize("text", ["جاوید کہاں ہے", "کام جاری ہے", "مجھے جواب دو", "جوس لا دو", "جاسوسی ناول"])
def test_words_that_only_look_like_his_name(text):
    assert words.without_name(text) == (text, False)


def test_a_name_that_only_the_english_recogniser_caught():
    assert words.without_name("ہے چارلس روم کھولو", other="Hey Jarvis, Chrome Colo.") == ("روم کھولو", True)


def test_name_in_conversation_stays_unless_it_is_a_greeting():
    assert words.without_name("شکریہ جاروس", already_talking=True) == ("شکریہ جاروس", True)
    assert words.without_name("ہے جاروس اور کل", already_talking=True) == ("اور کل", True)


def test_echo():
    spoken = urdu.in_urdu_letters("जी, आज शाम पाँच बजे आप की meeting है, और laptop की battery ज़रा कम है।")
    assert words.is_echo("شام پانچ بجے آپ کی میٹنگ ہے", spoken.partition(" laptop")[0])  # his ears write "meeting" in Urdu
    assert words.is_echo("لیپ ٹاپ کی بیٹری ذرا کم ہے", spoken)
    assert words.is_echo("لیپ ٹاپ کی بیٹ", spoken)  # cut off in the middle
    assert words.is_echo("سویرے اٹھا", "وہ روز صبح سویرے اٹھتا اور اپنے")
    assert words.is_echo("ہانے اسے", "اور اگلے سال اللہ نے اسے دگنا")
    assert not words.is_echo("کس کے ساتھ", "کل صبح سارہ کے ساتھ آپ کی میٹنگ ہے")
    assert not words.is_echo("نہیں", "بند کرنے سے reminder")
    assert words.is_echo("Laptop key battery's", spoken)  # the English recogniser heard it too
    assert not words.is_echo("کل شام کو کیا کرنا ہے", spoken)
    assert not words.is_echo("رکو", spoken)


# ---- the spoken yes ----


@pytest.mark.parametrize(
    ("answer", "other", "counts"),
    [
        ("ہاں کر دو", "Huh, Cardo.", True),
        ("جی", "G.", True),
        ("Yes.", "یس", True),
        ("ہاں کر دو", "Ha, Cardo?", True),
        ("ہاں", "Huh?", False),  # "What?", rather than "yes"
        ("جی", "G?", False),
        ("جی؟", "G.", False),
        ("جی کیا کہا", "G kya kaha.", False),
        ("ہاں", "Nahi.", False),  # the recognisers disagree about it
        ("Yeah.", "یہ نہیں", False),
        ("نہیں", "Nahi.", False),
        ("اچھا", "Acha.", False),
    ],
)
def test_a_yes_has_to_be_clear_in_both_hearings(tmp_path, monkeypatch, answer, other, counts):
    computer, asleep = PC(data=tmp_path), []
    monkeypatch.setattr("kuluchi.pc.go_to_sleep", lambda: asleep.append(True))
    with pytest.raises(NeedsYes):
        computer.power("sleep")
    computer.approval.heard(answer, other)
    if counts:
        computer.power("sleep")
        assert computer.approval.heard("نہیں رکو", "Nahi Ruko.")  # called off in time
    else:
        with pytest.raises(NeedsYes):
            computer.power("sleep")
    assert not asleep


def _hum(start, end):
    """One word on "mm", going from one pitch to another."""
    phase = 2 * np.pi * np.cumsum(np.geomspace(start, end, 5000)) / 16_000
    word = sum(np.sin(n * phase) / n for n in range(1, 12)) * np.hanning(5000)
    return np.pad(word, 4000) * 0.05 + np.random.default_rng(1).normal(0, 0.001, 13_000)


def test_a_question_goes_up_at_the_end():
    assert goes_up(_hum(110, 180)) and goes_up(_hum(190, 320))
    assert not goes_up(_hum(130, 100)) and not goes_up(_hum(210, 205))
    assert not goes_up(np.zeros(16_000)) and not goes_up(np.random.default_rng(1).normal(0, 0.01, 16_000))


# ---- the helper that listens for Urdu ----


def _help_that_crashes_on_the_graphics_chip(line, chips):
    if "vulkan" in chips:
        os._exit(3)
    line.send(("processor", []))
    with contextlib.suppress(EOFError):
        while len(line.recv()):
            line.send("ٹھیک ہے")


def test_a_faulty_graphics_driver_is_no_problem(monkeypatch):
    monkeypatch.setattr(hearing_urdu, "_help", _help_that_crashes_on_the_graphics_chip)
    transcriber = hearing_urdu.UrduTranscriber()
    assert transcriber(np.zeros(100)) == "ٹھیک ہے"
    transcriber.close()


# ---- Devanagari to Urdu letters ----


@pytest.mark.parametrize(
    ("said", "shown"),
    [
        ("जी, मौसम अच्छा है।", "جی، موسم اچھا ہے۔"),
        ("सही वक़्त पर याद दिला दूँगा।", "صحیح وقت پر یاد دلا دوں گا۔"),
        ("क्या मैं Chrome खोलूँ?", "کیا میں Chrome کھولوں؟"),
        ("तजुर्बे, मेहनत और एहसान", "تجربے، محنت اور احسان"),
        ("अल्लामा इक़बाल शायर थे।", "علامہ اقبال شاعر تھے۔"),
        ("بالکل, ठीक है।", "بالکل، ٹھیک ہے۔"),
        ("बारिश होगी, और हवा भी चलेगी।", "بارش ہو گی، اور ہوا بھی چلے گی۔"),  # گئی would be something else
        ("कई पहलुओं से", "کئی پہلوؤں سے"),
        ("वज़ीर-ए-आज़म, और आब-ओ-हवा", "وزیر اعظم، اور آب و ہوا"),
        ("अस्सलाम-ओ-अलैकुम! ईद-उल-फ़ित्र कल है।", "السلام علیکم! عید الفطر کل ہے۔"),
        ("दारुल-हुकूमत, बैनुल-अक़वामी और रोज़-ब-रोज़", "دارالحکومت، بین الاقوامی اور روز بروز"),
        ("काबुल-इस्लामाबाद", "کابل اسلام آباد"),
        ("स्विच, हॉल और बचाव", "سوئچ، ہال اور بچاؤ"),  # not in the table
        ("Just English, nothing else.", "Just English, nothing else."),
    ],
)
def test_urdu_letters(said, shown):
    assert urdu.in_urdu_letters(said) == shown


def test_slips_of_his_ears_are_mended():
    assert urdu.whole_words("کrوم کھولو please") == "کروم کھولو please"
    assert urdu.whole_words("وائی فائی کی سeٹنگس کھولے") == "وائی فائی کی سیٹنگس کھولے"


# ---- what the voice reads ----


@pytest.mark.parametrize(
    ("written", "read"),
    [
        ("10 लोग", "दस लोग"),
        ("कल 4:30 बजे", "कल साढ़े चार बजे"),
        ("5:45 बजे", "पौने छह बजे"),
        ("3.5 GB", "साढ़े तीन GB"),
        ("1,250 रुपये", "बारह सौ पचास रुपये"),
        ("1947 में", "उन्नीस सौ सैंतालीस में"),
        ("2026 में", "दो हज़ार छब्बीस में"),
        ("Windows 11 और K2 और 4G", "Windows eleven और K two और four G"),
        ("ہاں، 25 لوگ۔", "हां, पच्चीस लोग।"),  # in case Claude slips
    ],
)
def test_the_voice_gets_only_words_it_can_read(written, read):
    assert urdu.for_the_voice(written) == read


def test_speakable():
    assert words.speakable("**बारिश** का इमकान 30% है, और 21°C") == "बारिश का इमकान 30 फ़ीसद है, और 21 डिग्री"
    assert words.speakable("ये $24.50 या Rs. 500 का है।") == "ये 24.50 डॉलर या 500 रुपये का है।"


def test_sentences():
    sentences = words.Sentences()
    sentences.add("जी। कल मौसम अच्छा रहेगा, हल्की धूप होगी। और कुछ?")
    sentences.add(None)
    assert [sentences.next(0) for _ in range(3)] == ["जी।", "कल मौसम अच्छा रहेगा, हल्की धूप होगी।", "और कुछ?"]


# ---- what he says by himself ----


def every_phrase():
    for value in (value for name, value in vars(phrases).items() if name.isupper()):
        for group in value.values() if isinstance(value, dict) else [value]:
            yield from [group] if isinstance(group, phrases.Phrase) else group
    yield phrases.used_up("Claude", datetime.now() + timedelta(days=2))
    for phrase in (phrases.lost, phrases.silent, phrases.cant_start, phrases.troubled, phrases.out_of_reach, phrases.signed_out, phrases.now_using):
        yield phrase("Claude")
        yield phrase("GPT")


def test_every_phrase_can_be_said_and_shown():
    listed = list(every_phrase())
    assert len(listed) > 15
    for phrase in listed:
        assert not urdu.is_urdu(phrase.english) and urdu.is_urdu(phrase.urdu)
        assert not re.search(r"[\d\u0600-\u06ff]", urdu.for_the_voice(phrase.urdu))
        assert not re.search("[\u0900-\u097f]", urdu.in_urdu_letters(phrase.urdu))


def test_reminders_come_in_the_language_they_were_set_in():
    now = datetime.now()
    assert phrases.reminder("call the bank.", now) == "A reminder: call the bank."
    assert phrases.reminder("चाय उतार लीजिए।", now) == "याद दिला दूँ: चाय उतार लीजिए।"
    long_ago = datetime(2020, 5, 4, 9, 0)  # a Monday
    assert phrases.reminder("call the bank", long_ago).endswith(" That was for 9:00 AM on Monday.")
    assert phrases.reminder("चाय", long_ago) == "याद दिला दूँ: चाय। इस का वक़्त पीर को सुबह नौ बजे था।"


def test_claude_knows_about_urdu_only_if_it_is_on(tmp_path):
    both = Claude(Settings(voice="F1"), PC(data=tmp_path), deque())._instructions()
    assert "मैं कर सकती हूँ" in both and "Devanagari" in both
    assert "Urdu" not in Claude(Settings(urdu=False), PC(data=tmp_path), deque())._instructions()
