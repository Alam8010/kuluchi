"""The quick judgements about words: no models or sound needed."""

import pytest

from kuluchi import words


@pytest.mark.parametrize("text", ["Stop.", "Okay, stop!", "Jarvis stopped.", "Jarvis, stop talking please.", "Kuluchi, stop!", "Wait, wait.", "Never mind.", "That's enough."])
def test_stop(text):
    assert words.is_stop(text)


@pytest.mark.parametrize("text", ["Stop the music.", "Don't stop now, I like it", "Wait for me at the station.", "Quiet places in Lahore"])
def test_not_stop(text):
    assert not words.is_stop(text)


@pytest.mark.parametrize("text", ["Uh-huh.", "Mm-hmm.", "Yeah, okay.", "Right.", "Oh, nice.", "Got it."])
def test_acknowledgement(text):
    assert words.is_acknowledgement(text)


@pytest.mark.parametrize("text", ["Yeah, but what about Friday?", "Okay, open Chrome.", "Right, so tell me more about it"])
def test_not_acknowledgement(text):
    assert not words.is_acknowledgement(text)


@pytest.mark.parametrize("text", ["Yes.", "Yes, please.", "Yeah, go ahead.", "Um, sure.", "Okay, do it.", "Jarvis, yes!", "That's fine."])
def test_yes(text):
    assert words.is_yes(text)


@pytest.mark.parametrize(
    "text",
    ["No.", "Yes, but not now.", "Okay, wait.", "Don't.", "What's the weather?", "Yeah no.", "Sure, later.", "",
     "Yes I was telling her about the thing that we saw at the shop on Sunday", "I'm not sure.", "Yes?", "Okay, what's the time?",
     "Yes, but.", "Yes, but save my work first.", "Sure, in ten minutes."],
)  # fmt: skip
def test_not_yes(text):
    assert not words.is_yes(text)


@pytest.mark.parametrize("text", ["Sorry?", "What?", "Sorry, what did you say?", "Huh?", "Pardon me?", "Can you repeat that, please?"])
def test_pardon(text):
    assert words.is_pardon(text)


@pytest.mark.parametrize("text", ["Sorry.", "What time is it?", "Yes.", "Okay.", "What did you say about Friday?", "Really? Open Chrome.", ""])
def test_not_pardon(text):
    assert not words.is_pardon(text)


@pytest.mark.parametrize(
    "text",
    ["Remind me to", "Remind me too.", "I want too.", "Call the bank at", "I was thinking, um,", "Open the",
     "Can you find the file called...", "It's for my"],
)  # fmt: skip
def test_trails_off(text):
    assert words.trails_off(text)


@pytest.mark.parametrize("text", ["Who are you talking to?", "Me too.", "I'd like that too.", "Turn it on.", "I think so.", "Open my downloads folder.", ""])
def test_finished(text):
    assert not words.trails_off(text)


@pytest.mark.parametrize("text", ["And of Spain,", "and tomorrow", "What about Friday?", "Or the other one,"])
def test_follow_up(text):
    assert words.is_follow_up(text)


@pytest.mark.parametrize("text", ["And", "And the", "What about", "When I get back,", "And if it rains tomorrow I'll"])
def test_not_a_follow_up(text):
    assert not words.is_follow_up(text)


@pytest.mark.parametrize(
    ("text", "rest", "found"),
    [
        ("Hey Jarvis, what time is it?", "what time is it?", True),
        ("Hey, Jervis. Open Chrome.", "Open Chrome.", True),
        ("Hey Javis what's up", "what's up", True),
        ("see you tomorrow. Hey Jarvis, play some music.", "play some music.", True),
        ("Hey Jarvis.", "", True),
        ("Hey Travis, how are you?", "Hey Travis, how are you?", False),
        ("The service is slow today.", "The service is slow today.", False),
    ],
)
def test_name_when_woken(text, rest, found):
    assert words.without_name(text) == (rest, found)


def test_name_in_conversation_stays_unless_it_is_a_greeting():
    assert words.without_name("Thanks, Jarvis.", already_talking=True) == ("Thanks, Jarvis.", True)
    assert words.without_name("What time is it, Jarvis?", already_talking=True) == ("What time is it, Jarvis?", True)
    assert words.without_name("Hey Jarvis, and tomorrow?", already_talking=True) == ("and tomorrow?", True)


def test_echo():
    spoken = "The weather in Lahore looks clear this evening, with a light wind from the north."
    assert words.is_echo("clear this evening with a light", spoken)
    assert not words.is_echo("What about tomorrow evening?", spoken)
    assert not words.is_echo("Stop", spoken)
    assert words.is_echo("Once", "Once upon a")
    assert words.is_echo("s a good choice if", "Rust is a good choice if speed")  # cut off in the middle of a word
    assert words.is_echo("on a time there was a smoll", "Once upon a time there was a small village")
    assert not words.is_echo("What clockmaker?", "and everybody there knew the old clockmaker")
    assert not words.is_echo("Move it to five", "and after that nothing until the dentist at four")
    assert not words.is_echo("Why?", "Once upon a")
    assert not words.is_echo("the weather in Lahore", spoken + " " + "Tomorrow will be a little warmer. " * 5)  # long ago


def stream(text, size=3, room=1000):
    """Feeds text in small pieces, as Claude writes it. `room` is the time there is, except for the first piece."""
    sentences, out = words.Sentences(), []
    for more in [*(text[i : i + size] for i in range(0, len(text), size)), None]:
        sentences.add(more)
        while piece := sentences.next(room if out else 0):
            out.append(piece)
    assert sentences.done
    return out


@pytest.mark.parametrize("size", [1, 3, 7, 500])
def test_sentences(size):
    assert stream("Sure. It's sunny today, and Dr. Khan called at 5 p.m. about the results. Anything else?", size) == [
        "Sure.",
        "It's sunny today, and Dr. Khan called at 5 p.m. about the results.",
        "Anything else?",
    ]


def test_short_sentences_are_joined_but_the_first_comes_at_once():
    assert stream("Done. Yes. No. Maybe. That is all there is to say about that.") == [
        "Done.",
        "Yes. No. Maybe. That is all there is to say about that.",
    ]


def test_a_long_first_sentence_is_split_at_a_comma():
    first = stream("Well, the trains from Lahore to Karachi usually leave in the evening, although on Sundays there is an early one too.")[0]
    assert first.endswith(",")
    assert len(first) < 100


def test_pieces_are_shorter_when_there_is_little_time():
    text = "Canberra. It's known for being the purpose-built capital, home to Parliament House, the National Gallery and more."
    assert stream(text)[1:] == [text.removeprefix("Canberra. ")]
    assert stream(text, size=500, room=50) == [
        "Canberra.",
        "It's known for being the purpose-built capital,",
        "home to Parliament House,",
        "the National Gallery and more.",
    ]


def test_a_new_paragraph_ends_a_piece():
    assert stream("Let me check.\nIt's open until nine.") == ["Let me check.", "It's open until nine."]


@pytest.mark.parametrize("room", [-5, 10, 60, 1000])
@pytest.mark.parametrize("size", [1, 4, 500])
def test_nothing_is_lost(size, room):
    text = "One, two. Three! Is it 3.5? No: it's 4. Mr. Jones said so... and e.g. Ms. Lee agreed. OK. " + "Word after word " * 20
    assert " ".join(stream(text, size, room)) == text.strip()


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("**Done** — I've opened Chrome 😀.", "Done, I've opened Chrome ."),
        ("See [the docs](https://x.com/a) at https://www.example.com/page?x=1", "See the docs at example.com"),
        ("- First\n- Second", "First Second"),
        ("It's 21°C & 30% cheaper", "It's 21 degrees Celsius and 30 percent cheaper"),
        ("That's $24.50, not $1 or £3.05.", "That's 24 dollars and 50 cents, not 1 dollar or 3 pounds and 5 pence."),
        ("About $3.2 million, or Rs. 500", "About 3.2 million dollars, or 500 rupees"),
        ("😀", ""),
        ("...", ""),
    ],
)
def test_speakable(text, spoken):
    assert words.speakable(text) == spoken
