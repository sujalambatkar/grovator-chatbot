"""Small talk the bot answers itself, in code (0 tokens): a reaction ("interesting"), thanks, and questions about Grokie and what it is for.
3 Dec: "interesting" got a paragraph about a random sensor, and "what is the purpose of grokie" was refused. Whole-message matches only, so a real question
that merely contains such a word ("great idea for a project?") is never taken for small talk."""
import re

_POS = (r"(?:interesting|cool|nice|wow|awesome|great|amazing|neat|fun|good|perfect|wonderful|fantastic|excellent|sweet|lovely|brilliant|impressive|fascinating|"
        r"makes sense|got it|i see|understood|alright|okay|ok|haha+|lol|true|noted)")
ACK = re.compile(rf"\W*(?:(?:oh|ah|aha|wow|hmm+|ok(?:ay)?|so|well|yes)\W+)*(?:(?:that'?s|thats|that is|this is|it'?s|its|very|so|really|pretty|quite|how|that was)\s+)*{_POS}"
                 r"(?:\s+(?:one|stuff|thing|to know|to hear|info|idea))?(?:\s+(?:thanks|thank you))?\W*", re.I)
THANKS = re.compile(r"\W*(?:thanks?|thank you|thx|ty|cheers)(?:\s+(?:a lot|so much|very much|again|grokie|buddy))?\W*", re.I)
UNDERSTOOD = re.compile(r"\W*(?:(?:oh|ah|aha)\W+)*(?:ok(?:ay)?|got it|alright|understood|i see|makes sense|noted|true)\W*", re.I)   # "I followed", not a feeling: a plain "Great!"
BARE_OK = re.compile(r"\W*(?:ok(?:ay)?|got it|alright|understood)\W*", re.I)   # in the middle of a guide these mean "I am following", not small talk

_ABOUT = [
    r"(?:who|what|wat|waht) (?:are|r) you(?: really| exactly| actually)?",
    r"(?:who|what|wat|waht)(?:'?s| is) (?:grokie|your name|this (?:bot|chatbot|assistant|ai))",
    r"are you (?:a |an |the |this )?(?:the )?(?:ai|ai assistant|assistant|bot|chatbot|robot|grokie|human|real|person|ai bot|ai chatbot|an ai)",
    r"(?:what|wat|waht)(?:'?s| is) (?:the )?(?:purpose|point|job|role|goal|aim|use) of (?:grokie|you|this (?:bot|chatbot|assistant|ai)|the (?:bot|chatbot|assistant|ai(?: assistant)?))",
    r"(?:what|wat|waht)(?:'?s| is) your (?:purpose|job|role|goal|aim|use|point|name)",
    r"(?:what|wat|waht) (?:can|do|could) you (?:do|help(?: me)?(?: with)?|know|answer|teach)",
    r"what (?:are|r) you for",
    r"(?:how|in what way) can you help(?: me| us| students)?",
    r"what(?:'s| is) (?:this|grokie) (?:bot|chatbot|assistant|ai) (?:for|about)",
    r"(?:tell me about|introduce|describe|explain) (?:yourself|grokie|you)",
    r"who (?:made|built|created|developed|designed|programmed) (?:you|grokie)",
    r"what (?:should|can) i (?:ask|do) (?:you|here)",
    r"why (?:were you|are you|did they) (?:made|built|created|here)",
]
ABOUT = re.compile(r"\W*(?:(?:hi|hello|hey|so|ok(?:ay)?|and|but|please|pls)\W+)*(?:" + "|".join(_ABOUT) + r")(?:\s+(?:grokie|please|pls|exactly|really|then))?\W*", re.I)


def is_ack(message: str) -> bool:
    return bool(ACK.fullmatch(message.strip())) and not THANKS.fullmatch(message.strip())


def is_thanks(message: str) -> bool:
    return bool(THANKS.fullmatch(message.strip()))


def is_about_me(message: str) -> bool:
    return bool(ABOUT.fullmatch(message.strip()))


def is_understood(message: str) -> bool:
    return bool(UNDERSTOOD.fullmatch(message.strip()))


# ---- vague messages: nothing to go on -> an honest "tell me more", never a guess about a random sensor (3 Dec; list: eval/datasets/vague_questions.jsonl) ----
_ALWAYS_WORDS = {"idk", "i dont know", "dunno", "huh", "what", "hmm", "hmmm", "i dont understand", "i dont get it"}
_ALWAYS_PUNCT = re.compile(r"\W*(?:\?+|\.{2,})\W*")
_NO_CONTEXT = {
    "help", "help me", "i need help", "can you help me", "i have a problem", "i have a question", "got a question", "can i ask something", "i dont know", "dunno", "what", "how", "why",
    "when", "where", "which", "who", "tell me", "tell me something", "tell me more", "explain", "explain it", "explain this", "i dont understand", "i dont get it", "confused",
    "it doesnt work", "its not working", "not working", "something is wrong", "fix it", "fix this", "make it work", "do it", "do it for me", "what should i do", "what now", "what next",
    "how do i do it", "how to do this", "show me", "show me how", "give me an example", "another one", "more", "continue", "same", "again", "which one is best", "which is better",
    "is it good", "is this right", "what is this", "what is that", "what does it do", "how does it work", "what is it", "why is it like that",
}


def _norm(message: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]+", "", message.lower().replace("\u2019", "'").replace("'", ""))).strip()


def is_vague(message: str, has_context: bool) -> bool:
    """A message that says nothing on its own. With no chat yet, the whole list counts; in the middle of a chat only the hopeless ones ("?", "idk", "what"),
    because "how does it work" / "it doesn't work" then refer to what was just said and are answered from the chat."""
    n = _norm(message)
    n = re.sub(r"\s+(?:please|pls|plz)$", "", n)
    if _ALWAYS_PUNCT.fullmatch(message.strip()) or n in _ALWAYS_WORDS:
        return True
    return (not has_context) and n in _NO_CONTEXT
