"""What Kuluchi says by himself, without asking his brain first, in both of his languages.

The Urdu is in Devanagari, the letters his voice can read (see urdu.py), and
worded so that it suits a man's voice as well as a woman's.
"""

from __future__ import annotations

from datetime import datetime
from typing import NamedTuple

from . import urdu


class Phrase(NamedTuple):
    english: str
    urdu: str

    def said(self, in_urdu: bool) -> str:
        return self.urdu if in_urdu else self.english


# When an answer takes long.
STILL_WORKING = (
    Phrase("Still working on it.", "अभी इसी पर काम हो रहा है।"),
    Phrase("This is taking a little longer than usual.", "इस बार ज़रा ज़्यादा वक़्त लग रहा है।"),
    Phrase("Nearly there, I hope.", "बस थोड़ी देर और।"),
)

_LOOKING = (
    Phrase("Let me have a look.", "ज़रा देखूँ।"),
    Phrase("Let me see.", "एक नज़र डाल लूँ।"),
)

# Said straight away when something slow begins, so there is no long silence.
BEFORE_SLOW_THINGS = {
    "WebSearch": (
        Phrase("Let me look that up.", "ज़रा देख लूँ।"),
        Phrase("One moment, I'll check.", "एक लम्हा, अभी पता करते हैं।"),
        Phrase("Let me find out.", "अभी मालूम कर लेते हैं।"),
    ),
    "Agent": (
        Phrase("That deserves some proper thought. One moment.", "इस पर ज़रा ग़ौर करना पड़ेगा। एक लम्हा।"),
        Phrase("Let me think that through properly.", "ज़रा अच्छी तरह सोच लूँ।"),
    ),
    "mcp__pc__open_in_browser": (
        Phrase("On it.", "अभी करते हैं।"),
        Phrase("Opening it now.", "अभी खोलते हैं।"),
    ),
    "mcp__pc__look_at_screen": _LOOKING,
    "mcp__pc__read_screen": _LOOKING,
}

VOICE_SAMPLE = Phrase("Hello. This is how I sound now.", "और उर्दू में मेरी आवाज़ ऐसी है।")

# When something goes wrong.
STUMBLED = Phrase(
    "Sorry, something went wrong in my head. Please say that again.", "माफ़ कीजिए, मेरे ज़हन में कुछ गड़बड़ हो गई। ज़रा दोबारा कहिए।"
)
HELLO = Phrase("Hello! I'm awake, and I don't even need the internet.", "सलाम! मेरी नींद पूरी हो गई, और मुझे internet की भी ज़रूरत नहीं।")
NO_MODEL = Phrase(
    "Hello, I'm Kuluchi. I don't have a brain yet. Please press Models in my window, and choose one.",
    "सलाम, मेरा नाम Kuluchi है। अभी मेरे पास सोचने के लिए कोई model नहीं है। मेरी window में Models दबाइए, और एक चुन लीजिए।",
)
NOT_ENOUGH_MEMORY = Phrase(
    "The model on this PC didn't start. Closing some other programs may help, or choose a smaller model.",
    "इस computer वाला model नहीं चल सका। कुछ दूसरे programs बंद कर के देखिए, या कोई छोटा model चुन लीजिए।",
)
NOT_ALLOWED = Phrase(
    "ChatGPT says that your account can't be used with me. You can choose another model under Models.",
    "ChatGPT के मुताबिक़ आप का account मेरे साथ नहीं चल सकता। Models में से कोई और model चुन लीजिए।",
)
DONE = Phrase("Done.", "हो गया।")
GOOD_NIGHT = Phrase("Good night.", "शब बख़ैर।")


def staying_awake(minutes: float) -> Phrase:
    """`minutes` is infinity if they gave no time."""
    if minutes == float("inf"):
        return Phrase("All right, I'll stay awake until you tell me to go to sleep.", "ठीक है, जब तक आप सोने को नहीं कहेंगे, तब तक मेरी नींद की छुट्टी।")
    if minutes < 1:
        number, english, in_urdu = round(minutes * 60), "second", "second"
    elif minutes >= 60 and minutes % 30 == 0:
        number, english, in_urdu = minutes / 60, "hour", "घंटे"
    else:
        number, english, in_urdu = round(minutes), "minute", "मिनट"
    in_urdu = "घंटा" if in_urdu == "घंटे" and number == 1 else in_urdu
    return Phrase(f"All right, I'll stay awake for {number:g} {english}{'' if number == 1 else 's'}.", f"ठीक है, {number:g} {in_urdu} तक मेरी नींद की छुट्टी।")


# The brains that can have these problems are called "Claude" and "GPT".


def lost(name: str) -> Phrase:
    return Phrase(f"I lost my connection to {name}. Please say that again.", f"{name} से राब्ता टूट गया था। ज़रा दोबारा कहिए।")


def silent(name: str) -> Phrase:
    return Phrase(
        f"{name} isn't answering. Let's try that again in a minute.", f"{name} जवाब नहीं दे रहा। एक मिनट बाद फिर कोशिश करते हैं।"
    )


def cant_start(name: str) -> Phrase:
    return Phrase(
        f"I can't start {name} on this PC. The log file has the details.", f"इस computer पर {name} नहीं चल रहा। तफ़सील log file में है।"
    )


def troubled(name: str) -> Phrase:
    return Phrase(
        f"Something went wrong on {name}'s side. Please try again.", f"{name} की तरफ़ से कोई मसला हो गया है। ज़रा दोबारा कोशिश कीजिए।"
    )


def out_of_reach(name: str) -> Phrase:
    return Phrase(
        f"I can't reach {name} right now. Check the internet connection. Without internet, you can choose a local model under Models.",
        f"इस वक़्त {name} से राब्ता नहीं हो रहा। Internet देख लीजिए। Internet न हो तो Models में से कोई local model चुन लीजिए।",
    )


def signed_out(name: str) -> Phrase:
    return Phrase(
        f"I'm not signed in to {name}. Please press Models in my window, and sign in there.",
        f"{name} में sign in नहीं है। मेरी window में Models दबाइए, और वहाँ sign in कर लीजिए।",
    )


def bad_key(name: str) -> Phrase:
    return Phrase(
        f"{name} doesn't accept my key any more. Please press Models in my window, and connect it again.",
        f"{name} मेरी key क़ुबूल नहीं कर रहा। मेरी window में Models दबाइए, और उसे दोबारा जोड़ दीजिए।",
    )


def no_credit(name: str) -> Phrase:
    return Phrase(
        f"There isn't enough credit left on your {name} account. You can add some on their website, or choose another model under Models.",
        f"आप के {name} account में पैसे कम हैं। उन की website पर डाल दीजिए, या Models में से कोई और model चुन लीजिए।",
    )


def too_much(name: str) -> Phrase:
    return Phrase(
        f"{name} has reached its limit for now. Try again in a minute, or choose another model under Models.",
        f"{name} की हद फ़िलहाल पूरी हो गई है। एक मिनट बाद कोशिश कीजिए, या Models में से कोई और model चुन लीजिए।",
    )


def now_using(name: str) -> Phrase:
    return Phrase(f"All right, I'm thinking with {name} now.", f"ठीक है, अब मेरा दिमाग़ {name} है।")


def used_up(name: str, until: datetime | None = None) -> Phrase:
    """The plan's allowance is finished, and maybe when it comes back."""
    english, in_urdu = f"We've used up your {name} plan's allowance for now.", f"आप के {name} plan की हद फ़िलहाल पूरी हो गई है।"
    if until:
        today = until.date() == datetime.now().date()
        english += f" It comes back at {_clock(until)}{'' if today else f' on {until:%A}'}."
        in_urdu += f" {'आज' if today else urdu.weekday(until) + ' को'} {urdu.time_of_day(until)} फिर से शुरू होगी।"
    return Phrase(english, in_urdu)


def reminder(about: str, due: datetime) -> str:
    """A reminder is in the language in which it was set. If it comes late, he says when it was meant for."""
    about, late = about.rstrip(".।۔ "), (datetime.now() - due).total_seconds() > 300
    if urdu.is_urdu(about):
        when = f" इस का वक़्त {urdu.weekday(due)} को {urdu.time_of_day(due)} था।" if late else ""
        return f"याद दिला दूँ: {about}।{when}"
    when = f" That was for {_clock(due)} on {due:%A}." if late else ""
    return f"A reminder: {about}.{when}"


def _clock(when: datetime) -> str:
    return f"{when:%I:%M %p}".removeprefix("0")
