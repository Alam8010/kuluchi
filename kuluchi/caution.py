"""Which clicks and keys need a spoken yes first, and which are never made.

Free:         searching, opening links, scrolling, opening menus, moving around
Needs a yes:  whatever sends, pays, deletes, installs, downloads, agrees to something or hands in a form
Never:        typing passwords and other secrets, and proving that he is human

It goes by the words on a button, in English and Urdu, and by what is around it.
When in doubt he asks: one question too many is better than one too few.
"""

from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

from .looking import CONTROLS, Look, Thing
from .words import plain


def _any_of(english: str, urdu: str, whole: bool = False) -> re.Pattern[str]:
    """Finds any of these words, or with `whole` only names that consist of nothing else."""
    either = "|".join([english, *map(plain, urdu.split("|"))])
    return re.compile(rf"^(?:{either})$" if whole else rf"\b(?:{either})\b")


_SENDS = _any_of(
    r"send|resend|reply|submit|publish|tweet|retweet|repost|share|upload|invite|(?:video |voice )?call|rsvp|^comment|^post(?! office)|"
    r"(?:add|post|leave|write) (?:an? |your )?(?:comment|reply|review|answer)|(?:make|go|set) (?:it )?public|"
    r"^request|^notify me|^print|^(?:dis)?like(?: this.*)?$|^(?:un)?follow|^(?:un)?block|^report|^unfriend|^connect|add (?:as )?(?:a )?friend|go live|"
    r"^schedule(?: (?:send|post|message|meeting|call))?$|turn in|hand in|mark as done|paper (?:air|aero)?plane|"
    r"(?:finish|end|complete) (?:\w+ )?(?:test|exam|quiz|attempt|assessment|assignment|survey|application|registration|form)|"
    r"^commit|^merge|^deploy|^push(?: changes| commits)?$|^create (?:pull request|issue|release|repository)",
    "بھیجیں|بھیجو|بھیجیے|بھیجئے|بھیجیئے|بھیج دیں|بھیج دو|بھیج|ارسال|سینڈ|پوسٹ|شائع|شیئر|تبصرہ|جواب دیں|جمع کرائیں|جمع کروائیں|جمع کریں|سبمٹ|کال|اپ لوڈ|اپلوڈ|دعوت دیں|پرنٹ|"
    "فالو|بلاک|رپورٹ|دوست بنائیں",
)
_PAYS = _any_of(
    r"pay|buy|purchase|place (?:\w+ )?(?:order|bid|bet)|^bet(?: now)?$|order (?:now|again|today)|re ?order|^order$|"
    r"complete (?:\w+ )?(?:order|purchase)|check ?out|donate|bid|transfer|withdraw|deposit|top up|recharge|renew|reserve|rent|invest|trade|sell|"
    r"^swap$|upgrade|(?:go|get) (?:premium|pro|plus)|redeem|claim|trial|^try (?:\w+ )?(?:for )?free|^get (?:it )?now|"
    r"add (?:funds|money|credit|balance)|"
    r"^book(?: now| an?\b.*| your\b.*| this\b.*| ticket.*| flight.*| hotel.*| room.*| table.*)?$",
    "خریدیں|خریدو|خریدیے|خریدئے|خریدیئے|خرید لیں|خرید|فروخت|بیچیں|بیچیے|ریزرو|خریداری|ادائیگی|ادا کریں|پے|پیمنٹ|آرڈر|چیک آؤٹ|بک کریں|بکنگ|عطیہ|منتقل|منتقلی|ری چارج|اپ گریڈ",
)
_DELETES = _any_of(
    r"delete|deletion|remove|erase|discard|wipe|reset|uninstall|unsubscribe|deactivate|revert|roll ?back|move to (?:\w+ )?(?:bin|trash)|"
    r"restore (?:\w+ )?(?:defaults?|settings)|^replace|^forget(?! (?:your )?password)|^ban|^kick(?! ?off)|^suspend|"
    r"^(?:trash|bin|dustbin|rubbish|garbage)(?: (?:can|bin|icon|button|symbol))?$|"
    r"format (?:disk|drive|card|this|now)|^format$|overwrite|replace all|empty (?:\w+ )?(?:bin|trash|spam|junk|folder)|"
    r"(?:dont|do not|without) sav(?:e|ing)|end task|purge|destroy|terminate|clean ?up|"
    r"clear (?:\w+ )?(?:all|history|data|browsing|cache|cookies|list|chat|everything|recent|notifications?|form|basket|cart)|"
    r"leave (?:\w+ )?(?:group|chat|meeting|call|team|server)|"
    r"(?:close|cancel|end) (?:\w+ )?(?:account|order|subscription|membership|booking|reservation|appointment|plan|trial)|"
    r"shut down|restart|relaunch|reboot|hibernate|^sleep$|(?:sign|log) ?out|(?:sign|log) ?off",
    "حذف|مٹائیں|مٹائیے|مٹایئے|مٹا دیں|مٹا دو|مٹاؤ|ڈیلیٹ|ہٹائیں|ہٹائیے|ہٹایئے|ہٹا دیں|ہٹاؤ|نکالیں|نکال دیں|"
    "اکاؤنٹ بند|گروپ چھوڑیں|ری سیٹ|شٹ ڈاؤن|ری اسٹارٹ|ری سٹارٹ|ختم کریں|خالی کریں|صاف کریں|ان انسٹال|لاگ آؤٹ|سائن آؤٹ|دوبارہ شروع",
)
_GETS = _any_of(
    r"install|update now|update all|^update$|check for updates|^get$|^get (?:the )?(?:app|extension)|^run|(?:run|open|keep) anyway|^keep$|^enable|^activate|download|export|"
    r"add to (?:chrome|edge|firefox|opera|browser|desktop|home ?screen)|add (?:extension|app)|"
    r"save (?:link|image|picture|video|audio|target|page|attachment|to disk|to device|all attachments)",
    "انسٹال|اپ ڈیٹ|اپڈیٹ|ڈاؤن لوڈ|ڈاؤنلوڈ",
)
_AGREES = _any_of(
    r"accept|agree|allow|approve|confirm|verify|authori[sz]e|grant|^sign$|sign (?:up|in|now)|signup|signin|log ?in|register|enroll?|join|subscribe|vote|"
    r"apply (?:now|for)|easy apply|create (?:\w+ )?account|continue (?:with|as)|^trust|unsafe",
    "درخواست دیں|دستخط|ووٹ|قبول|اجازت|متفق|تصدیق|منظور|رجسٹر|سائن اپ|سائن ان|لاگ ان|اندراج|شامل ہوں|سبسکرائب",
)
_RISKS = {
    "may send or publish something": _SENDS,
    "may cost money": _PAYS,
    "may delete or end something": _DELETES,
    "may install, start or download something": _GETS,
    "may agree to something or sign in": _AGREES,
}
FORM = "may hand in what is filled in there"

# These say nothing about what they do. That depends on what is written around them.
_VAGUE = _any_of(
    r"ok|okay|yes|y|continue|proceed|next|done|finish|apply|go|save|open|start|sure|i understand|got it|complete|clear|leave|"
    r"yes .*|continue .*|proceed .*|save (?:and|changes).*",
    "ٹھیک ہے|اوکے|ہاں|جی ہاں|جاری رکھیں|آگے|آگے بڑھیں|اگلا|مکمل|مکمل کریں|شروع کریں|محفوظ کریں|کھولیں",
    whole=True,
)
_LAST_STEP = _any_of(  # those of them that a form can end with
    r"ok|okay|yes|y|done|finish|complete|apply|save|sure|proceed|yes .*|proceed .*|save (?:and|changes).*",
    "ٹھیک ہے|اوکے|ہاں|جی ہاں|مکمل|مکمل کریں|محفوظ کریں",
    whole=True,
)
_YES = _any_of(r"ok|okay|yes|y|yes .*|sure|confirm|proceed|continue|i am sure|im sure", "ٹھیک ہے|اوکے|ہاں|جی ہاں|جاری رکھیں", whole=True)
_ASKS = _any_of(  # how a page asks, or warns
    r"are you sure|do you (?:\w+ )?(?:want|wish)|would you like|about to|you agree|permanent\w*|irreversibl\w+|(?:cant|cannot|can not) be undone|"
    r"by (?:clicking|continuing|proceeding|pressing|tapping|signing|placing|submitting)|please confirm|confirm (?:that|this|the|your|to)|"
    r"will (?:be )?(?:\w+ )?(?:delet|remov|eras|charg|bill|sen[dt]|publish|shar|submi|los[et]|cancel|clos|overwrit|install)\w*",
    "کیا آپ|یقین ہے|جائے گا|جائے گی|جائیں گے|جائیں گی|واپس نہیں|ہمیشہ کے لیے|مستقل طور",
)
_RISKY_TALK = _any_of(
    r"(?:delet|remov|eras|discard|wip|permanent|undone|sen[dt]|submi|resubmi|repeated|publish|pa(?:y|id)|buy|purchas|order|charge|subscri|install|"
    r"download|format|reset|restart|shut|overwrit|replac|agree|terms|los[et]|unsaved)\w*|not (?:be )?saved|without saving",
    "حذف|مٹانا|مٹائیں|ڈیلیٹ|بھیجنا|بھیجیں|ادائیگی|ادا|خریدنا|خریداری|آرڈر|انسٹال|ڈاؤن لوڈ|ختم|منتقل|شرائط",
)
_NO = _any_of("no|n", "نہیں|جی نہیں", whole=True)
_SAVING = _any_of("(?:un)?save[ds]?|saving", "محفوظ|سیو")
_PAYING = _any_of(r"check ?out|payments?|billing|pay|place order|order review|review order|basket|cart", "ادائیگی|چیک آؤٹ")
_HARMLESS = _any_of(
    r"cancel|close|dismiss|no|no thanks|no thank you|not now|later|maybe later|remind me later|skip|back|go back|previous|more|less|"
    r"(?:use |allow |accept )?(?:only|just) (?:strictly )?(?:necessary|essential|required).*|.*without accepting|"
    r"(?:use |allow |accept )?(?:strictly )?(?:necessary|essential|required) .*only|(?:necessary|essential) cookies|"
    r"menu|help|home|settings|zoom in|zoom out|(?:continue|keep) (?:shopping|browsing|reading)|(?:clear|reset|remove) (?:all )?(?:filters?|selection)|"
    r"play|pause|(?:un)?mute|(?:exit )?full ?screen|(?:next|previous) (?:page|slide|photo|picture|image|video|song|track)|load more|refresh|reload|"
    r"undo|redo|copy|select all|bold|italic|underline|emojis?|insert \w+|attach(?: files?)?|compose|new (?:tab|window|message|chat)|"
    r"sort(?: by \w+)?|filters?|details|minimi[sz]e|maximi[sz]e|add to (?:cart|basket|bag|wish ?list|favou?rites|queue|playlist)",
    "منسوخ|منسوخ کریں|بند کریں|نہیں|جی نہیں|ابھی نہیں|بعد میں|واپس|مسترد|مسترد کریں|مزید|چھوڑیں",
    whole=True,
)
# So is whatever begins like this, unless there is more to it: "View and pay", "Don't wait, buy now".
_HARMLESS_START = re.compile(r"(?:show|see|view|read|hide|expand|collapse|reject|decline|deny|refuse|(?:dont|do not|never) (?!sav)\w+)\b")
_MORE_TO_IT = re.compile(r"[,;:.!&/+|–—]|\b(?:and|or|then|to)\b", re.IGNORECASE)
_LEAD_IN = re.compile(r"(?:(?:yes|ok|okay|please|just|permanently|confirm|and|or|then|to|i want to|(?:click|tap|press)(?: here)? to) )+")
_SEARCH = _any_of(r"search|find|look up|lookup|looking for|where (?:to|are you going)", "تلاش|سرچ|ڈھونڈیں|ڈھونڈو|ڈھونڈ|کھوج")
_SEARCH_BUTTON = _any_of(r"(?:\w+ )?search(?: \w+)?", "تلاش|تلاش کریں|سرچ|سرچ کریں", whole=True)
_HANDS_IN = _any_of("send|submit|post|reply|publish", "بھیجیں|بھیج دیں|ارسال کریں|جمع کرائیں")  # if a form has a button like this, that is the one
_SECRET = _any_of(
    r"password|passcode|passphrase|pass code|pin|pin code|cvv|cvc|security code|one time (?:code|password)|otp|verification code|"
    r"card number|credit card|debit card|secret key|recovery (?:code|key|phrase)|seed phrase|private key",
    "پاس ورڈ|پاسورڈ|پن|پن کوڈ|خفیہ کوڈ|تصدیقی کوڈ|کارڈ نمبر",
)
_SIGNS = set("× ✕ ✖ x X ‹ › « » < > ← → ↑ ↓ ▲ ▼ ▶ ⏸ + - − … ⋮ ☰ ≡ ?".split())  # what some buttons have for a name; none of them does any harm
_CHECKABLE = re.compile(r"[a-z\d\u0600-\u06ff]")  # has letters that the lists above know about
_HUMAN = re.compile(r"\b(?:not a robot|(?:you are|youre|i am|im) (?:a )?human|captcha)\b")

_DOWNLOAD = _any_of("download", "ڈاؤن لوڈ|ڈاؤنلوڈ")
_LITTLE_WORDS = set(
    "now it this that all my your the a an here for free to from file item order account list cart basket comment message post app page "
    "windows today online me us of them these messages items files comments posts orders".split()
    + plain("کریں کرو کیجیے کیجئے دیں دو لیں ابھی یہ اسے سب اکاؤنٹ").split()
)
_URDU_ORDER = re.compile(r"(?:یں|یے|ئے|کرو|دو|لو)$")  # there, the verb comes last: "delete the account" is "اکاؤنٹ حذف کریں"
_ALSO_TOPICS = set(  # as a link, one of these alone only leads to a page about it, as in the menu of a site for flats: Buy, Rent, Sell
    "buy rent sell trade book order invest transfer renew reserve upgrade donate call report schedule post comment request run get update".split()
)

# Addresses that lead to a file rather than a page, and files that are programs.
_FILES = re.compile(
    r"\.(?:exe|msi|msix\w*|appx\w*|apk|dmg|pkg|iso|img|bat|cmd|ps1|vbs|scr|jar|reg|lnk|zip|rar|7z|t?gz|tar|xz|docx?|docm|xlsx?|xlsm|pptx?|pptm|csv|"
    r"mp3|mp4|mkv|avi|mov|wav|flac|epub|mobi|torrent)$",
    re.IGNORECASE,
)
_PROGRAMS = re.compile(r"\.(?:exe|msi|msix\w*|appx\w*|bat|cmd|ps1|vbs|scr|jar|reg|lnk|hta)\b", re.IGNORECASE)

_FILLED_IN = {"slider", "number box", "drop-down list", "checkbox", "option"}
_ONLY_CHOOSES = _FILLED_IN | {"text box", "tab", "tree item"}  # what comes of it is up to a button
_EDITORS = {"notepad.exe", "winword.exe", "wordpad.exe", "onenote.exe", "powerpnt.exe"}  # there, Enter only starts a new line
_TABLES = {"excel.exe"}  # there, it only goes to the next cell
_BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
START_MENU = {"searchhost.exe", "startmenuexperiencehost.exe", "searchapp.exe"}  # and there, it can start any program


# ---- boxes ----


def is_search_box(box: Thing) -> bool:
    """Enter in it only looks something up. In any other box it may send what is written there."""
    if box.kind != "text box" or box.secret:
        return False
    if box.role == "searchbox" or "search" in box.where or is_address_bar(box):
        return True
    called = plain(f"{box.name} {box.hint}")
    if box.many_lines:  # Google's looks like that, but most of these are for messages
        return box.role == "combobox" and bool(_SEARCH.search(called))
    return bool(re.search("(?<!re)search", box.id.lower()) or _SEARCH.search(called))  # (not "research")


def is_address_bar(box: Thing) -> bool:
    """The browser's own, which searches as well."""
    return box.kind == "text box" and "page" not in box.where and box.name.lower().startswith(("address and search", "search with", "search or enter"))


def is_secret(box: Thing) -> bool:
    """Passwords, PINs, codes and card numbers. Only the person types these."""
    return box.secret or box.kind == "text box" and bool(_SECRET.search(plain(f"{box.name} {box.hint}")))


def takes_text(focus: Thing | None, look: Look) -> bool:
    """Can he write where the cursor is? Anywhere else, a space presses a button, and in some mail pages a single "#" deletes a message."""
    if focus is None or focus.kind not in CONTROLS:
        return not look.address  # not every program tells
    cell = focus.role == "gridcell" or focus.kind == "list item" and not look.address  # of a table
    return focus.kind in {"text box", "number box"} or cell


def fills_in(thing: Thing) -> bool:
    """Does a click on it change what a form will hand in?"""
    return "page" in thing.where and (thing.kind in {"checkbox", "option"} or thing.kind == "list item" and "drop-down list" in thing.where)


# ---- clicks and keys ----


def asks_for_a_human(thing: Thing) -> bool:
    return bool(_HUMAN.search(plain(thing.name)))


def downloads(address: str) -> str:
    """The name of the file that an address leads to, or "" for an ordinary page."""
    try:
        name = unquote(urlsplit(address).path).rpartition("/")[2]
    except ValueError:
        return ""
    return name if _FILES.search(name) else ""


def why_ask_before_click(thing: Thing, look: Look, filled_in: str = "") -> str:
    """What a click on it may do that needs a yes, or "" if there is nothing to worry about.

    `filled_in` says whether he has "written" something on this page that wasn't a search, or "ticked" something. After that it is
    "before", as long as he is on the same site and hasn't handed it in.
    """
    if thing.kind in _ONLY_CHOOSES:
        return ""
    name = plain(thing.name or thing.hint) or plain(_in_words(thing.id))
    if thing.kind == "link" and downloads(thing.value):
        return "may download a file"
    if thing.kind == "link" and _leads_to_a_page(thing.value, look.address):
        agrees = _YES.search(name) and _RISKY_TALK.search(question_around(thing, look))
        return "may do what is asked there" if agrees else _what_a_link_does(name)
    if _PROGRAMS.search(thing.name) or name.startswith(("open", plain("کھول"))) and _PROGRAMS.search(thing.near):
        return "may start a program"
    if not name:
        return "has no name, so nobody knows what it does" if thing.kind == "button" and thing.name.strip() not in _SIGNS else ""
    if thing.kind not in {"button", "menu item"} and len(name.split()) > 4:
        return _what_a_link_does(name)  # hardly a button, unless it is "Yes, permanently delete my account"
    if thing.kind == "button" and look.window.process in _BROWSERS and not look.address:  # its own windows, for choosing a file
        if _SAVING.search(name):
            return "may download a file"
        if name.startswith(("open", plain("کھول"))):
            return "may hand a file to the website"
    if _only_a_search(thing, name):
        return ""
    if _NO.search(name) and _SAVING.search(question_around(thing, look)):
        return "may throw away what isn't saved"
    if _HARMLESS.search(name):
        return ""
    if start := _HARMLESS_START.match(name):
        return _risk(_LEAD_IN.sub("", name[start.end() :].strip(), count=1)) if _MORE_TO_IT.search(thing.name or thing.hint) else ""
    if risk := _risk(name):
        return risk
    if thing.kind in {"button", "menu item", "link"} and not _CHECKABLE.search(name):
        return "has a name in letters that can't be checked here"
    if _VAGUE.search(name):
        if _RISKY_TALK.search(question_around(thing, look)):
            return "may do what is asked there"
        if _PAYING.search(_place(look)):
            return "may cost money"
        saves_a_document = "page" not in thing.where and _SAVING.search(name)  # that sends nothing
        if (filled_in in {"written", "ticked"} or filled_in and _LAST_STEP.search(name)) and not saves_a_document:
            return FORM
    elif thing.kind not in {"button", "link"} or thing.opens or thing.state:  # (a link that leads nowhere is really a button)
        return ""
    return FORM if "page" in thing.where and (filled_in == "written" or _ends_a_form(thing, look)) else ""


def why_ask_before_enter(focus: Thing | None, look: Look, filled_in: str = "") -> str:
    """The same for the Enter key, which does something with whatever has the cursor."""
    if look.window.process in START_MENU:
        return "may start a program"
    if focus is None or focus.kind not in {"text box", "link", "button", "menu item", "list item"} | _ONLY_CHOOSES:
        return "may send or start something"
    if focus.kind == "text box":
        if is_search_box(focus):
            return "may download a file" if is_address_bar(focus) and downloads(focus.value) else ""
        only_moves_on = focus.many_lines and look.window.process in _EDITORS or "dialog" not in focus.where and look.window.process in _TABLES
        return "" if only_moves_on else "may send what is written there"
    if focus.kind in _FILLED_IN and focus.state != "open" and "search" not in focus.where:  # there, it is for the whole form
        return FORM
    pressed = [focus]
    if focus.kind not in {"button", "link", "menu item"} and "page" not in focus.where and len(look.things) < 60:
        pressed += [t for t in look.things if t.kind == "button"]  # a small window has a main button for Enter, but it doesn't tell which
    return next(filter(None, (why_ask_before_click(thing, look, filled_in) for thing in pressed)), "")


def question_around(thing: Thing, look: Look) -> str:
    """What is written in the dialog that a button belongs to, or what the page asks next to it: the question that it answers."""
    dialogs = [t for t in look.things if t.role == "dialog" and t.contains(thing)]
    if dialogs:
        inside, title = look.things[dialogs[-1].start : dialogs[-1].end], ""
    elif "page" in thing.where and thing.end:  # many pages ask without a proper dialog
        before, after = look.things[max(0, thing.start - 25) : thing.start], look.things[thing.end : thing.end + 8]
        before, after = ([t for t in part if t.kind in {"text", "heading"} and "page" in t.where] for part in (before, after))
        inside, title = [t for t in before[-6:] + after[:3] if _ASKS.search(t.plain)], ""
    elif "page" not in thing.where and len(look.things) < 60:  # a small window is a dialog itself
        inside, title = look.things, look.window.title
    else:
        return ""
    said = [title, *(t.name for t in inside if t is not thing and (t.kind in {"text", "heading", "checkbox", "option"} or t.role == "dialog"))]
    said = plain(" ".join(dict.fromkeys(filter(None, said))))
    return re.sub(r"\d+ (?:seconds?|minutes?|سیکنڈ|منٹ)", "", said)  # if it counts down, the question is still the same


# ---- helpers ----


def _risk(name: str) -> str:
    return next((risk for risk, words in _RISKS.items() if words.search(name)), "")


def _what_a_link_does(name: str) -> str:
    """Links only open pages, whatever those are about: "How to delete a file", "Government buys new trains", "Sign in".

    But one that is just called "Delete", "Log out" or "Free download for Windows" may do it at once.
    """
    name = _LEAD_IN.sub("", name, count=1) if _LEAD_IN.match(name) else name
    if name in _ALSO_TOPICS or re.match("book (?!now)", name):
        return ""
    if _DOWNLOAD.search(name) and len(name.split()) <= 6:
        return "may download a file"
    for risk, words in _RISKS.items():
        if words is _AGREES:
            continue
        if found := words.match(name):
            short = len(name.split()) <= 3 and re.match(r"(?:delete|remove|erase|discard|uninstall)\b", name)  # "Delete photo"
            if short or set(name[found.end() :].split()) <= _LITTLE_WORDS:
                return risk
        elif words.search(name) and _URDU_ORDER.search(name) and len(name.split()) <= 4:
            return risk
    return ""


def _leads_to_a_page(link: str, page: str) -> bool:
    """Not the kind of link that is really a button: those have "#" for an address, or a piece of program."""
    address, _, part = link.partition("#")
    return link.startswith(("http://", "https://")) and (address != page.partition("#")[0] or "#" not in link or bool(part.strip("!/")))


def _only_a_search(thing: Thing, name: str) -> bool:
    """The button next to a search box. But not "Clear search history"."""
    name = re.sub(r"^(?:submit|send|start|run)(?: |$)(?=$|.*\bsearch\b)", "", name)
    return ("search" in thing.where or bool(_SEARCH_BUTTON.search(name))) and not _risk(name)


def _place(look: Look) -> str:
    try:
        return plain(f"{look.title} {unquote(urlsplit(look.address).path)}" if look.address else look.window.title)
    except ValueError:
        return plain(look.title)


def _ends_a_form(button: Thing, look: Look) -> bool:
    """The button that comes right after some boxes to fill in."""
    links = 0
    for thing in reversed(look.things[max(0, button.start - 25) : button.start]):
        if thing.contains(button) or not thing.name and thing.kind != "text box":
            continue
        if thing.kind == "text box" and "page" in thing.where:
            return not is_search_box(thing)
        links += thing.kind == "link"  # "Forgot password?", "Terms", "Privacy"
        if thing.kind in {"heading", "list item", "tab"} or links > 3 or thing.kind == "button" and _HANDS_IN.match(thing.plain):
            return False
    return False


def _in_words(name_in_code: str) -> str:
    """sendMessageButton, btn-send"""
    return re.sub(r"(?<=[a-z])(?=[A-Z])|[-_]", " ", name_in_code)
