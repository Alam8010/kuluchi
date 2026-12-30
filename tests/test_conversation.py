"""Whole conversations in the pretend room. These run in real time, so they take about five minutes."""

import asyncio
import time

import pytest

from kuluchi.approval import Stopped
from kuluchi.events import Heard, NewBrain, Woke
from kuluchi.words import plain
from tests.room import PretendBrain, Stage

STORY = (
    "Once upon a time, a lighthouse stood on a lonely rock. Every night its keeper climbed the long stairs and lit "
    "the lamp. One winter a storm arrived, stronger than any before it. The keeper stayed awake for three days, and "
    "every ship came home safely."
)
URDU_STORY = (
    "एक दफ़ा का ज़िक्र है, एक गाँव में एक बूढ़ा किसान रहता था। वो रोज़ सुबह सवेरे उठता और अपने खेतों की तरफ़ निकल जाता। एक साल बारिश बिल्कुल नहीं हुई और "
    "सारी फ़सल सूख गई। मगर उस ने हिम्मत नहीं हारी, और अगले साल अल्लाह ने उसे दुगना दिया।"
)
REPLIES = {
    "just been started": "Hello there.",
    "france": "Paris.",
    "spain": "Madrid, of course.",
    "story": STORY,
    "weather": "Tomorrow looks sunny.",
    "bank": "I will remind you.",
    "good night": "Sleep well. [end]",
    "type": "All done.",
    "rice": "[quiet]",
    "بیٹری": "जी, battery पचास फ़ीसद है। क्या charger लगाना है?",
    "کہانی": URDU_STORY,
    "موسم": "कल मौसम साफ़ रहेगा।",
    "خدا حافظ": "ख़ुदा हाफ़िज़। [end]",
}

LINES = [
    "I have a dentist appointment tomorrow.",
    "Hey Kuluchi, what is the capital of France?",
    "What is the capital of France?",
    "And of Spain?",
    "Good night.",
    "Tell me a story.",
    "Mm-hmm.",
    "Actually, what about the weather tomorrow?",
    "Tell me the story again.",
    "Stop.",
    "Remind me to",
    "call the bank at five.",
    "Did you put the rice on?",
    "Type a long letter.",
    "Hey chicken, बैटरी कितनी है?",
    "जी हाँ।",
    "एक कहानी सुनाओ।",
    "हाँ, अच्छा।",
    "अच्छा, और कल मौसम कैसा रहेगा?",
    "रुको।",
    "ख़ुदा हाफ़िज़।",
    "Hey chicken.",
    "Hey chicken, open the kitchen door.",
    "The chicken is ready, come and eat.",
    "Stay awake for two minutes.",
    "Go to sleep.",
    "Tell me the story, and then stop.",
]


@pytest.fixture(scope="module")
def stage():
    stage = Stage(PretendBrain(REPLIES))
    stage.rehearse(*LINES)
    return stage


@pytest.fixture(autouse=True)
def fresh(stage):
    stage.brain.asked.clear()
    stage.brain.interrupted = 0
    stage.states.clear()
    stage.captions.clear()


async def _started(stage):
    await stage.until("speaking")
    await stage.until("listening")
    stage.brain.asked.clear()


def test_another_brain(stage):
    async def scene(s):
        await _started(s)
        s.talk.post(NewBrain("gpt", "GPT"))
        await s.until("speaking")  # he says which one it is now
        await s.until("listening")
        assert s.brain.used == ["gpt"] and not s.brain.asked
        await s.until("asleep")
        woken = s.brain.woken
        await s.say("Hey Kuluchi, what is the capital of France?")
        await s.until("speaking")
        assert s.brain.woken == woken + 1 and len(s.brain.asked) == 1  # it could get ready while they were talking

    asyncio.run(stage.run(scene))


def test_wake_answer_follow_up_and_sleep(stage):
    async def scene(s):
        await _started(s)
        await s.until("asleep")  # nobody said anything, so he goes to sleep
        await s.say("I have a dentist appointment tomorrow.")  # not for him
        await asyncio.sleep(1.5)
        assert s.state == "asleep" and not s.brain.asked

        done = await s.say("Hey Kuluchi, what is the capital of France?")
        await s.until("speaking")
        print(f"\nanswer began {time.monotonic() - done:.2f} s after the question (the brain pretends to need 0.3 s)")
        await s.until("listening")
        await s.say("And of Spain?")  # no wake word needed now
        await s.until("speaking")
        await s.until("listening")
        assert [plain(q) for q in s.brain.asked] == ["what is the capital of france", "and of spain"]
        await s.say("Good night.")
        await s.until("asleep", within=6)

    asyncio.run(stage.run(scene))


def test_the_other_name_and_staying_awake(stage):
    async def scene(s):
        await _started(s)
        await s.until("asleep")
        await s.say("The chicken is ready, come and eat.")  # there is no "hey"
        await asyncio.sleep(1.5)
        assert s.state == "asleep"
        done = await s.say("Hey chicken.")  # only his name
        await s.until("listening", within=3)
        print(f"\nawake {time.monotonic() - done:.2f} s after his name")
        assert not s.brain.asked
        await s.say("Stay awake for two minutes.")
        await s.until("speaking")
        await s.until("listening")
        assert s.vigil.startswith("awake until") and not s.brain.asked
        await asyncio.sleep(9)  # twice as long as he would wait normally
        assert s.state == "listening"
        await s.say("And of Spain?")  # without his name
        await s.until("speaking")
        await s.until("listening")
        await s.say("Did you put the rice on?")  # not meant for him, but that doesn't end it either
        await s.until_asked(2)
        await asyncio.sleep(2)
        await s.say("Stop.")
        await asyncio.sleep(2)
        assert s.state == "listening" and s.vigil
        await s.say("Go to sleep.")
        await s.until("asleep", within=6)
        assert not s.vigil and len(s.brain.asked) == 2

    asyncio.run(stage.run(scene))


def test_interruptions(stage):
    async def scene(s):
        await _started(s)
        await s.say("Tell me a story.")
        await s.until("speaking")
        await asyncio.sleep(2.5)
        begun = time.monotonic()
        await s.say("Mm-hmm.")  # he may pause, but must go on
        await asyncio.sleep(1.5)
        assert s.audio.busy and s.brain.interrupted == 0 and len(s.brain.asked) == 1

        begun = time.monotonic()
        await s.say("Actually, what about the weather tomorrow?")
        print(f"\nfell silent {s.room.quiet_since(begun):.2f} s after being interrupted")
        assert s.room.quiet_since(begun) < 0.9
        await s.until("speaking")
        assert "cut you off" in s.brain.asked[-1] and "lighthouse" in s.brain.asked[-1]
        assert "safely" not in s.brain.asked[-1]  # only what was really heard
        await s.until("listening")

        await s.say("Tell me the story again.")
        await s.until("speaking")
        await asyncio.sleep(1.5)
        await s.say("Stop.")
        await asyncio.sleep(1.8)
        assert not s.audio.busy and s.state == "listening"  # quiet, and nothing more to say

    asyncio.run(stage.run(scene))


@pytest.mark.parametrize("stop", ["Stop.", "रुको।"])
def test_stop_while_his_hands_are_at_work(stage, stop):
    typed = []  # when each letter was typed

    def type_a_letter():
        stage.brake.work_for(stage.brake.turn)
        try:
            for _ in range(1500):  # half a minute's work
                stage.brake.check()
                typed.append(time.monotonic())
                time.sleep(0.02)
        except Stopped:
            typed.append("stopped")

    async def scene(s):
        await _started(s)
        await s.say("Type a long letter.")
        await s.until_asked(1)
        await asyncio.sleep(1.5)
        await s.say("Mm-hmm.")  # he holds still until he is sure that nothing more is coming, then goes on
        await asyncio.sleep(2.8)
        assert typed[-1] != "stopped" and time.monotonic() - typed[-1] < 0.1
        begun = time.monotonic()
        await s.say(stop)
        await asyncio.sleep(1.8)
        assert typed.pop() == "stopped"
        print(f"\nhis hands stood still {typed[-1] - begun:.2f} s after they began to say it")
        assert typed[-1] - begun < 0.7
        assert not s.audio.busy and s.state == "listening"  # and he has nothing more to say

    stage.brain.does = {"type": type_a_letter}
    try:
        asyncio.run(stage.run(scene))
    finally:
        stage.brain.does = {}


def test_urdu_and_english_in_one_conversation(stage):
    async def scene(s):
        await _started(s)
        await s.until("asleep")
        done = await s.say("Hey chicken, बैटरी कितनी है?")
        await s.until("speaking")
        print(f"\nanswer began {time.monotonic() - done:.2f} s after the question (the brain pretends to need 0.3 s)")
        await s.until("listening")
        assert "بیٹری کتنی ہے" in s.captions[-1]
        await s.say("What is the capital of France?")  # the other language, without being told
        await s.until("speaking")
        await s.until("listening")
        assert plain(s.brain.asked[-1]) == "what is the capital of france"

        await s.say("एक कहानी सुनाओ।")
        await s.until("speaking")
        await asyncio.sleep(3)
        await s.say("हाँ, अच्छा।")  # he may pause, but must go on
        await asyncio.sleep(1.5)
        assert s.audio.busy and s.brain.interrupted == 0 and len(s.brain.asked) == 3
        begun = time.monotonic()
        await s.say("अच्छा, और कल मौसम कैसा रहेगा?")
        print(f"\nfell silent {s.room.quiet_since(begun):.2f} s after being interrupted")
        assert s.room.quiet_since(begun) < 0.9
        await s.until("speaking")
        assert "cut you off" in s.brain.asked[-1] and "گاؤں" in s.brain.asked[-1] and "کل موسم" in s.brain.asked[-1]
        await s.until("listening")

        await s.say("एक कहानी सुनाओ।")
        await s.until("speaking")
        await asyncio.sleep(1.5)
        await s.say("रुको।")
        await asyncio.sleep(1.8)
        assert not s.audio.busy and s.state == "listening"
        await s.say("ख़ुदा हाफ़िज़।")
        await s.until("asleep", within=8)

    asyncio.run(stage.run(scene))


def test_his_own_echo_in_urdu(stage):
    async def scene(s):
        await _started(s)
        for n in range(2):
            s.talk.post(Woke())
            s.talk.post(Heard("کہانی سناؤ", urdu=True))
            await s.until("speaking")
            start = time.monotonic()
            while s.audio.busy or s.talk._reply:  # the whole story, with his own echo in the microphone
                await asyncio.sleep(0.05)
            pause = s.room.longest_pause(start, time.monotonic())
            print(f"\nstory {n + 1}: longest pause {pause:.2f} s, strictness {s.ears.strictness}, asked {s.brain.asked}")
            await asyncio.sleep(1)
            assert s.brain.asked == ["کہانی سناؤ"] * (n + 1) and s.brain.interrupted == 0
            assert pause < 0.8

    stage.canceller = False  # the hardest case
    try:
        asyncio.run(stage.run(scene))
    finally:
        stage.canceller = True


def test_patience_and_his_own_echo(stage):
    async def scene(s):
        await _started(s)
        await s.say("Remind me to")
        await asyncio.sleep(1.0)  # thinking...
        await s.say("call the bank at five.")
        await s.until("speaking")
        assert len(s.brain.asked) == 1 and "remind me to" in s.brain.asked[0].lower() and "bank" in s.brain.asked[0]
        await s.until("listening")

        await s.say("Did you put the rice on?")  # said to someone else; Claude stays quiet
        await s.until_asked(2)
        await asyncio.sleep(1)
        assert s.state in ("listening", "asleep") and not s.audio.busy

        s.talk.post(Woke())
        s.talk.post(Heard("Tell me a story."))
        await s.until("speaking")
        begun, start = len(s.states), time.monotonic()
        while s.audio.busy or s.talk._reply:  # the whole story, with his own echo in the microphone
            await asyncio.sleep(0.05)
        pause = s.room.longest_pause(start, time.monotonic())
        print(f"\nlongest pause in the story: {pause:.2f} s")
        assert pause < 0.8
        assert len(s.brain.asked) == 3 and s.brain.interrupted == 0
        assert [state for _, state in s.states[begun:]] in ([], ["listening"])  # never paused by his own voice

    asyncio.run(stage.run(scene))


def test_a_room_with_terrible_echo(stage):
    """Loud, distorting speakers: his own voice may make him pause at first, but he must never answer himself."""

    async def scene(s):
        await _started(s)
        for _ in range(2):
            asked = len(s.brain.asked)
            s.talk.post(Woke())
            s.talk.post(Heard("Tell me a story."))
            await s.until("speaking")
            while s.audio.busy or s.talk._reply:
                await asyncio.sleep(0.05)
            await asyncio.sleep(1.5)
            assert len(s.brain.asked) == asked + 1 and s.brain.interrupted == 0
        assert all(question.endswith("Tell me a story.") for question in s.brain.asked)
        print("\nstrictness ended at", s.ears.strictness)

    stage.echo, stage.distortion = 2.0, 6.0
    try:
        asyncio.run(stage.run(scene))
    finally:
        stage.echo, stage.distortion = 0.5, 0.0


def test_without_any_echo_cancellation(stage):
    """If the canceller can't cope at all, he still knows his own voice when he hears it."""

    async def scene(s):
        await _started(s)
        for n in range(2):
            s.talk.post(Woke())
            s.talk.post(Heard("Tell me a story."))
            await s.until("speaking")
            start = time.monotonic()
            while s.audio.busy or s.talk._reply:
                await asyncio.sleep(0.05)
            pause = s.room.longest_pause(start, time.monotonic())
            print(f"\nstory {n + 1}: longest pause {pause:.2f} s, strictness {s.ears.strictness}, asked {s.brain.asked}")
            await asyncio.sleep(1)
            assert s.brain.asked == ["Tell me a story."] * (n + 1) and s.brain.interrupted == 0
            assert pause < 0.8  # he didn't even stumble

    stage.echo, stage.canceller = 0.5, False
    try:
        asyncio.run(stage.run(scene))
    finally:
        stage.canceller = True
