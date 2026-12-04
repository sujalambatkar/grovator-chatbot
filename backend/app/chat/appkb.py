"""Application assistant: entity detection + deterministic, structured answers from the file-based knowledge base.

Anything that must be exactly right (wiring tables, block order, code, thresholds, "not documented yet") is built from the YAML
here, in code: 0 LLM tokens and nothing the model could get wrong. Everything else falls through to retrieval (grounded
answers) or to the general-knowledge path.
"""
import difflib

from app.guardrails.format import renumber
import re
from dataclasses import dataclass, field

from app.chat.faq import FaqIndex, render as render_faq
from app.guardrails.hazard import detect_hazard
from knowledge.loader import Knowledge

HEALTH_NOTE = ("Remember: this is a learning project, not a medical device. For real health concerns, "
               "talk to a doctor or a trusted adult.")
PALETTE_FOOTER = ""
NOT_DOCUMENTED = "I don't have that detail yet. Please ask your teacher."
_HEALTH = re.compile(r"\b(?:spo2|oxygen|heart ?rate|heartrate|bpm|pulse(?: rate)?|oximeter|ecg|blood pressure|health|healthy|diagnos\w*|medical|doctor|covid)\b", re.I)
_MEDIA_URL = "/media/"


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9.]+", " ", s.lower()).strip()


def needs_health_note(message: str, answer: str) -> bool:
    return bool(_HEALTH.search(message)) and "learning project" not in answer.lower()


def with_health_note(message: str, answer: str) -> str:
    return f"{answer}\n\n{HEALTH_NOTE}" if needs_health_note(message, answer) else answer


@dataclass
class Entities:
    applications: list[str] = field(default_factory=list)
    sensors: list[str] = field(default_factory=list)
    blocks: list[str] = field(default_factory=list)
    kits: list[str] = field(default_factory=list)
    weak: list[str] = field(default_factory=list)   # applications hinted only by weak words (led, spo2, ...)

    @property
    def strong(self) -> bool:
        return bool(self.applications or self.sensors or self.blocks or self.kits)

    @property
    def any(self) -> bool:
        return self.strong or bool(self.weak)

    def merge(self, other: "Entities") -> "Entities":
        return Entities(*[list(dict.fromkeys(a + b)) for a, b in zip(
            (self.applications, self.sensors, self.blocks, self.kits, self.weak),
            (other.applications, other.sensors, other.blocks, other.kits, other.weak))])


@dataclass
class AppAnswer:
    kind: str
    text: str
    sources: list[str]
    table: dict | None = None            # {"title", "columns", "rows", "note"}
    blocks: list[dict] = field(default_factory=list)   # [{"order", "title", "description"}]
    code: list[dict] = field(default_factory=list)     # [{"title", "language", "code", "note"}]
    images: list[dict] = field(default_factory=list)   # [{"url", "caption", "verified"}]
    footer: str = ""                     # small print shown under the structured parts (block list, table...)
    grounded: bool = True


# ------------------------------------------------------------------ question shapes (strict; a wrong template is worse than a model call)
_WIRING = re.compile(r"\b(?:connect\w*|wir(?:e|es|ed|ing)|plug\w*|attach\w*|hook\w*|pins?|gpio|pinout|ports?|terminals?|circuit)\b|\bwhere\b[^?.!]{0,40}\bgo(?:es)?\b", re.I)
_LINE_BY_LINE = re.compile(r"\bline[ -]?by[ -]?line\b|\b(?:explain|walk me through|go through|describe)\b[^?.!]*\b(?:the )?(?:whole |full |entire )?(?:code|program|script)\b"
                           r"|\bwhat does (?:the|this|my) (?:code|program|script) do\b", re.I)
_BLOCKS = re.compile(r"\bwhich blocks?\b|\bwhat blocks?\b|\bblocks? (?:do i|will i|should i|to|are) (?:need|use|needed|required)\b|\bblocks? (?:order|stack|sequence|needed|required)\b"
                     r"|\border of (?:the )?blocks\b|\b(?:order|stack|stacking|arrange|sequence)\b[^?.!]{0,30}\bblocks\b|\bwhich (?:block|blocks) (?:to|do)\b|\bblock programming steps\b", re.I)
_CODE = re.compile(r"\b(?:show|give|display|see|print|share|need|want|send|get)\b[^?.!]{0,40}\b(?:code|program|script)\b|^\W*(?:the )?(?:full |complete |micropython )?(?:code|program)\W*$", re.I)
_STEPS = re.compile(r"\b(?:5|five)[ -]?step|\bsteps? (?:to|of|in|for) (?:build|make|do|complete|solve|the (?:project|lesson|application|challenge))|\bhow (?:do|can|should) i (?:build|make|do|start|begin|complete) (?:this|the|a|my)?\s*(?:project|lesson|application|challenge|pulse|oximeter|health)|\bwhere (?:do|should) i start\b|\bstep[- ]by[- ]step\b|\bwhat are the steps\b", re.I)
_THRESH = re.compile(r"\bthreshold|\bnormal oxygen|\blow oxygen|\b(?:which|what) leds?\b|\bleds? (?:mean|means|show|shows|indicate|indicates|light|lights|glow)\b"
                     r"|\b(?:bpm|heart ?rate|spo2)[^?.!]{0,25}\b(?:range|band|limit|level|cut ?off|boundary|high|medium|low|normal)\b|\b(?:high|medium|low) (?:heart ?rate|bpm)\b|\b(?:95|90|80)\b", re.I)
_EXTRA = re.compile(r"\bvideo\b|\bresources?\b|\bhome ?assignment\b|\breflection\b|\bextension question|\bfood for thought\b|\bwhat should i think about\b", re.I)
_SENSOR_NAME = r"(?:pulse ?oximeter|oximeter|pulse sensor|max30102|heart rate sensor|spo2 sensor)"
_WHAT_DOES = re.compile(rf"^\W*(?:what(?:'s| is| does| do)?|how does|how do|explain|tell me about|describe)\s+(?:a |an |the |this |my )?{_SENSOR_NAME}s?(?:\s+\w+){{0,4}}\W*$", re.I)
_BUILD = re.compile(r"\b(?:how (?:do|can|should|to) (?:i |we )?(?:create|build|make|do|complete|set ?up|start)|how to (?:create|build|make|set ?up))\b[^?.!]{0,40}\b(?:this|the|a|my)?\s*(?:application|app|project|lesson|pulse|oximeter|health monitor\w*)"
                    r"|\b(?:required|needed|necessary) (?:sensors?|parts|components|hardware|materials)\b|\bwhat (?:sensors?|parts|components|hardware|materials) (?:do i|are|will i|should i)\b|\bwhat do i need\b|\b(?:parts|components|materials) (?:list|needed|required)\b"
                    r"|\bstep[- ]by[- ]step\b|\bbuild guide\b|\bcreate this (?:application|project)\b", re.I)
_FACT_Q = re.compile(r"\b(?:i2c|i²c)? ?address\b|\bfrequency\b|\bbaud(?: rate)?\b|\bwhich interface\b|\bwhat interface\b|\b(?:i2c|uart)\b[^?.!]{0,20}\b(?:or|and)\b[^?.!]{0,20}\b(?:uart|i2c)\b|\bvariable names?\b|\bdevice type\b|\bsensor type\b", re.I)
_CODE_TOKEN = re.compile(r"[a-z_][a-z0-9_]*(?:\.[a-z0-9_]+)*\([^)]*\)|\bwhile true\b|\bi2c\([^)]*\)", re.I)
_VOLT_Q = re.compile(r"\bvolt(?:age|s)?\b|\bpower supply\b|\bhow much power\b", re.I)
# one attribute of the sensor (not its description): "what is the range / accuracy / current of X"
_ATTR_Q = re.compile(r"\b(?:range|accuracy|accurate|precision|resolution|current|amps?|power consumption|consum\w*|draws?|sensitivity|response time|lifespan|size|weight|price|cost|temperature range)\b", re.I)
_SHIFT_RULE = "Do not assume 5V signals are safe for ESP32 GPIOs; use level shifting when required."
_SHIFT_PLAIN = "Don't assume a 5V signal is safe for the ESP32's pins: use level shifting when needed."
_TROUBLE = re.compile(r"\bnot working\b|\bnot (?:detect|reading|respond|turn|light|show)\w*|\bdoes(?:n't| not)\b|\bwon'?t\b|\bwrong\b|\bproblem|\berror\b|\bbroken\b|\bfix\b|\bissue\b|\bwhat if\b|\bfaulty\b", re.I)
# "how does it work" is not "what is it": the card would repeat the definition (1 Dec screenshot); the model explains the working
# "which sensors out of these are used in measuring distance", "which one detects gas": a capability, answered from the sensors' own descriptions
_CAPABILITY = re.compile(r"\b(?:which|what)\s+(?:(?:one|ones|sensors?|modules?|parts?|components?|devices?|outputs?|actuators?|of (?:these|them|those)|out of (?:these|them|those))\b[^?.!]{0,30}?\s+)?"
                         r"(?:(?:can|could|will|would|do|does|is|are)\s+(?:be\s+)?)?(?:(?:used|use[sd]?)\s+(?:for|in|to)\s+|(?:good|best) for\s+)?"
                         r"(?P<verb>measur\w*|detect\w*|sens(?:e|es|ing)\b|track\w*|monitor\w*|read\w*|check\w*|mak(?:e|es|ing)|produc\w*|play\w*|emit\w*)\s*(?P<what>[^?.!]{2,60})", re.I)
_OUTPUT_VERB = re.compile(r"^(?:mak(?:e|es|ing)|produc\w*|play\w*|emit\w*)$", re.I)   # "which one MAKES a sound": an output, not the sound sensor
_CAP_STOP = frozenset("the a an of out these them those this that in on for to and or my our your things thing something object objects it level levels value values amount how much many is are can be "
                      "used use kit sensor sensors module modules part parts".split())
_CAP_SYN = {"fire": "flame", "heat": "temperature", "hot": "temperature", "cold": "temperature", "far": "distance", "wetness": "moisture",
            "noise": "sound", "beep": "sound", "beeping": "sound", "buzz": "sound", "buzzing": "sound", "movement": "motion", "moving": "motion", "people": "motion", "smoke": "gas", "rain": "rain", "weight": "weight"}
# a project named by what it is for ("earthquake detector", "parking sensor"): the word its sensor's description uses
_PROJECT_SYN: dict[str, tuple[str, ...]] = {
    **{k: (v,) for k, v in _CAP_SYN.items()},
    "earthquake": ("vibration",), "tremor": ("vibration",), "quake": ("vibration",), "shake": ("vibration",), "shaking": ("vibration",),
    "parking": ("distance", "buzzer"), "obstacle": ("distance",), "tank": ("distance",), "plant": ("moisture",), "plants": ("moisture",),
    "garden": ("moisture",), "irrigation": ("moisture", "pump"), "watering": ("moisture", "pump"), "intruder": ("motion", "buzzer"),
    "theft": ("motion", "buzzer"), "burglar": ("motion", "buzzer"), "weather": ("temperature",), "pollution": ("air",), "dark": ("light",),
    "night": ("light",), "alarm": ("buzzer",), "alert": ("buzzer",), "warning": ("buzzer",), "fan": ("motor",), "door": ("servo",)}
_HOW_WORKS = re.compile(r"\bhow (?:does|do|did) [^?.!]{0,50}\bwork\b|\bhow (?:it|they|this|that) works?\b|\bworking principle\b|\bprinciple of\b", re.I)
_ABOUT = re.compile(r"^\W*(?:what(?:'s| is| are| does| do)|how (?:does|do) [^?.!]{1,50} work|explain|tell me about|describe|about|info(?:rmation)? (?:on|about)|details? (?:of|about|on))\b", re.I)
# Templates (0-token answers) are for PLAIN questions only. A negated or qualified question is read by the model, whatever it mentions.
_QUALIFIED = re.compile(r"\b(?:not|never|without|only|why|important|safe|safely|dangerous|risky|didn'?t|don'?t|doesn'?t|isn'?t|aren'?t|can'?t|won'?t|wasn'?t|didnt|dont|doesnt|isnt|arent|cant|wont)\b|n't\b", re.I)
_PLAIN_LEAD = re.compile(r"^\W*(?:(?:please|and|ok|okay|so|now|also|then|hey|hi|hello)\W+)*(?:how|what|whats|which|where|show|list|give|tell|display|explain|describe|define|connect|wire|plug|attach|hook|name|pins?|pinout|wiring|blocks?|sensors?)\b", re.I)
_LOOKUP = re.compile(r"\b(?:locate|find|where)\b", re.I)
# the record's wiring rows are sent only when the question is about wiring, power, the kit or something not working (30 Nov: "what is it used in"
# carried both kits' wiring and pin lists, ~200 tokens nobody asked for)
_NEEDS_WIRING = re.compile(
    r"\b(?:volt\w*|power\w*|supply|\d(?:\.\d)? ?v|ground|gnd|vcc|kits?|controller|esp ?32|gateway|board|safe\w*|short\w*|burn\w*|current)\b"
    r"|\b(?:not|never|doesn'?t|does not|won'?t|isn'?t|is not|can'?t|cannot|didn'?t|stopped|stops)\b[^?.!]{0,30}\b(?:work\w*|turn\w*|run\w*|start\w*|respond\w*|on|light\w*|read\w*|detect\w*|beep\w*|spin\w*|move\w*|show\w*)\b"
    r"|\bkeeps?\b|\bstuck\b|\bbroken\b|\bfix\b|\bproblems?\b|\btroubleshoot\w*|\bwrong\b|\bwhat if\b", re.I)
_PURPOSE_Q = re.compile(r"\b(?:used? for|uses|good for|purpose|applications?|real[- ]world|examples? of|in real life|what can i (?:do|build|make)|benefits?|advantages?)\b", re.I)

# ---- template coverage (28 Nov: "what is it used in" got the "What it is" card) -------------------------------------------------------
# A template answers a question only if EVERY word is covered: the template's own vocabulary, a sensor/kit/block name, or filler.
# Any word left over ("used in", "made of", "battery", "when wet") means the student asked something the card does not say: the model reads it.
_FILLER = set("""please pls and ok okay so now also then hey hi hello the a an it its it's this that these those my i me you your
    sensor sensors module modules device devices kit board one s us we our exactly actually just again quickly briefly simply""".split())
_ABOUT_WORDS = set("""what whats is are was does do how work works working explain tell about describe info information on details detail of
    mean means meant measure measures detect detects sense senses""".split())
_CONNECT_WORDS = set("""how do does should i to connect connecting connected connection connections wire wires wiring wired plug plugged
    attach attached hook hooked up pin pins gpio gpios pinout port ports terminal terminals circuit where go goes which what are is
    with into together show give tell explain need needs both each them all and use uses number numbers of on
    vcc vin gnd ground sda scl trig echo d0 a0 do ao rx tx rxd txd signal data out sig""".split())
_PROGRAM_WORDS = set("blocks block program code build create make project application steps".split())
_VOLT_WORDS = set("""what which how much is are does do it need needs voltage voltages volt volts v power powered supply run runs use uses
    require requires required operating operate work works working at on input many of""".split())


def uncovered_words(message: str, allowed: set[str], strong: list) -> list[str]:
    """The words of the question that neither the template's vocabulary, a known name, nor filler explains."""
    t = norm(message)
    for pat, _kind, _ident in strong:
        t = pat.sub(" ", t)
    return [w for w in re.findall(r"[a-z0-9']+", t.replace("’", "'")) if w not in _FILLER and w not in allowed and not w.isdigit() and not re.fullmatch(r"v\d+", w)]

_EXAMPLE = re.compile(r"\bexample (?:code|program)|\bsample (?:code|program)|\bpython file\b", re.I)
# "how many sensor is currently available?", "number of sensors", "total modules": a COUNT question (3 Dec)
_COUNT_Q = re.compile(r"\bhow many\b[^?.!]{0,30}\b(?:sensors?|modules?|devices?|actuators?|components|peripherals)\b|\b(?:number|total|count) of\b[^?.!]{0,15}\b(?:sensors?|modules?|devices?|actuators?)\b|\btotal (?:number of )?(?:sensors?|modules?|devices?)\b", re.I)
_LIST_Q = re.compile(r"\b(?:list|show|give me|name)\b[^?.!]{0,12}\b(?:all|every)\b[^?.!]{0,15}\b(?:sensor|module|device|actuator)\b|\b(?:which|what|list|show|give me|all|how many|name)\b[^?.!]{0,30}\b(?:sensors|modules|devices|actuators|components|peripherals)\b|\bsensors? list\b", re.I)
# "which sensors for a smart home / irrigation system": the student wants parts that FIT a purpose, not the kit's catalog (2 Dec: got all 59 listed)
_PURPOSE = re.compile(r"\b(?:for|in|to (?:build|make|create|solve|monitor|automate|detect|measure|control|track|protect)|required for|needed for|suit\w*|fit\w*)\s+(?:a |an |my |our |the |this )?(?!(?:kit|gateway|esp32|grovator|me|you|us|them|it)\b)[a-z][\w -]{2,40}", re.I)
_CATALOG_AXIS = re.compile(r"\b(?:i2c|uart|usb|analog|analogue|digital|relay|input|output|interface|documented|available|kit|gateway|esp32|grovator|supported|compatible|connect(?:ed)?)\b", re.I)
# "list all the blocks", "no all the blocks", "show me every block", "the full list of blocks"
_ALL_BLOCKS = re.compile(r"\ball (?:of )?(?:the )?blocks?\b|\bevery block\b|\b(?:full|complete|entire|whole) (?:list|set|palette) of (?:the )?blocks?\b|\bwhole block (?:list|palette|sheet)\b|\bblocks? list\b", re.I)
_POWER_YN = re.compile(r"\b(?:power|powered|run|supply|supplied|feed|connect|use|work)\w*\b[^?.!]{0,40}?\b(\d+(?:\.\d+)?)\s?v\b", re.I)
_PINRULE_Q = re.compile(r"\b(?:which|what|list|show|tell me)\b[^?.!]{0,30}\b(?:pins?|gpio|ports?|connectors?|terminals?)\b[^?.!]{0,40}\b(?:digital|analog|i2c|uart|relay|rx|tx|sda|scl|motor|keypad)\b"
                        r"|\b(?:digital|analog|i2c|uart|relay)\b[^?.!]{0,15}\b(?:pins?|gpio)\b|\bwiring rules\b|\bpin (?:rules|connection rules)\b", re.I)
_MEASURE = re.compile(r"\bhow\b[^?.!]{0,40}\b(?:find|finds|detect|detects|count|counts|measure|measures|calculate|calculates|calculated|work out|works out|get|gets)\b[^?.!]{0,30}\b(?:heart ?beats?|beats?|bpm|heart rate|spo2|oxygen)\b|\bhow (?:does|do) the (?:block )?code (?:measure|work|read|find)\b", re.I)
_GENERIC_REF = re.compile(r"(?:^|\b(?:the|my|this|our|that|a|an|your|connect|connecting|wont|won't|not|does|do|is|are|why|how)\s+)sensor\b|\b(?:the|this|my|our) (?:sensor|circuit|project|application|app|lesson|kit|program|code|blocks?|leds?)\b|\b(?:it|this|these|them|wires?|pins?|steps?|blocks?)\b|\bshows? 0\b|\bstart\b|\bsensors? (?:are|is)\b", re.I)
_SPEC_Q = re.compile(r"\b(?:the )?(?:weight|price|cost|size|dimensions?)\s+(?:of|for)\b|\bhow much (?:does|is|do)\b|\b(?:price|cost|warranty)\b|\bwhere (?:to|can i) buy\b|\bhow (?:heavy|big|large)\b", re.I)
_CODE_WORDS = re.compile(r"\bpython\b|\bmicropython\b|\bscript\b|\bsource\b|\bsnippet\b|\bimplementation\b|\bc\+\+\b|\barduino\b|(?<!block )\bcodes?\b(?! block)", re.I)
_LED_Q = re.compile(r"\bled[ _]?([123])\b", re.I)
_DEF_CUE = re.compile(r"\b(?:do|does|work|works|working|is|are|mean|means|for|use|used|measure|measures)\b", re.I)
_CALC_Q = re.compile(r"\bformula\b|\bequation\b|\bcalculat\w*|\bcompute\w*|\bconvert\w*|\bhow (?:is|are) [^?.!]{0,40}(?:measured|calculated|computed|found|worked out|determined)\b"
                     r"|\b(?:explain|describe)\b[^?.!]{0,40}\b(?:in detail|in depth|concept|principle|physics|maths?|working)\b|\bin (?:detail|depth)\b"
                     r"|\b(?:how|what)\b[^?.!]{0,50}\b(?:read|get|find|measure|display|show|work out)\b[^?.!]{0,40}\bin (?:centi\w*|cm|met(?:er|re)s?|mm|inch\w*|celsius|fahrenheit|\u00b0c|kelvin|ppm|percent|%|lit(?:er|re)s?|ml|volts?|amps?|kg|grams?|pascals?|hpa|lux|db)\b"
                     r"|\b(?:which|what) units?\b|\bunits? (?:of|for|is|are)\b"
                     r"|\bhow (?:does|do|can) (?:it|they|this|that|the [\w -]{1,30}?) (?:measure|calculate|work out|compute)\b", re.I)
# "how do I write / run / save code on this platform": the editor's steps are not documented, so they are never invented
_EDITOR_HOWTO = re.compile(r"\bhow (?:do|can|should|would) (?:i|we|you)\b[^?.!]{0,30}\b(?:write|make|create|start|run|execute|upload|flash|save|share|open|test|debug)\b"
                           r"[^?.!]{0,30}\b(?:code|coding|program\w*|projects?|blocks?|editor|sketch)\b|\bhow (?:do|can) (?:i|we) (?:code|program)\b", re.I)
# a block named in an answer: **Name** block, "Name" block, the Name block
_BLOCK_REF = re.compile(r"(?:\*\*([^*\n]{2,60})\*\*|[\u201c\"]([^\u201d\"\n]{2,60})[\u201d\"])\s*(?:\([^)\n]{0,40}\)\s*)?blocks?\b"
                        r"|\b(?i:the|a|an)\s+([A-Z][\w\-]*(?:\s+[A-Z0-9\[][\w\-\]]*){0,5})\s+blocks?\b"
                        r"|\*\*([^*\n]{2,60}?)\s+blocks?\*\*"                                                        # **Water Pump block**
                        r"|blocks?\s*\((?:e\.g\.,?|for example,?|like|such as)\s*[\u201c\"]([^\u201d\"\n]{2,60})[\u201d\"]")
_BLOCK_ARROW = re.compile(r"blocks?\s*(?:\u2192|->|:)\s*\*\*([^*\n]{2,60})\*\*")   # DHT11 block -> **Read Temperature** (checked on its own: matches overlap)   # block (e.g., "Read Temperature")
_REWRITE_Q = re.compile(r"\bsimplif\w*|\bsimpler\b|\bsimply\b|\bsimple (?:words|terms|way|language|english)\b|\beasier\b|\beasy to understand\b|\bshorter\b|\bshorten\b|\bbrief(?:ly)?\b|\bsummari[sz]e\b|\btl;?dr\b|\beli5\b"
                         r"|\brephrase\b|\breword\b|\belaborate\b|\bexpand\b|\bmore (?:detail|details|about (?:it|that|this))\b|\bin (?:more )?detail\b|\bfor example\b|\bsimpler? version\b|\b(?:easy|simple|kid|child)[- ]?friendly\b"
                         r"|\b(?:explain|say|tell me|describe)\b[^?.!]{0,12}\b(?:again|better|differently|more|once more)\b|\b(?:i )?(?:did ?n[o'\u2019]?t|don[\u2019']?t|do not|can[\u2019']?t) (?:understand|get)\b|\bconfus\w*\b"
                         r"|\bwhat do you mean\b|\bcan you repeat\b|\bonce more\b|\bsay (?:that|it) again\b", re.I)
# the WHOLE message asks for an example of the previous answer: "example", "give one example", "another one please", "a real life example"
# ("give an example of an I2C sensor" has its own topic, so it is not this)
_EXAMPLE_FU = re.compile(r"^\W*(?:(?:please|pls|ok|okay|and|so|now|can you|could you|can i get|i want|i need)\W+)*(?:give|show|tell|share|send)?\s*(?:me|us)?\s*"
                         r"(?:an?|one|another|some|more|any|1|2|two|a few|few)?\s*(?:more\s+|other\s+)?(?:simple\s+|easy\s+|real[- ]?(?:life|world)\s+|everyday\s+|daily life\s+|practical\s+)?"
                         r"(?:examples?|analog(?:y|ies)|one)\s*(?:of (?:it|that|this|them)|for (?:it|that|this|them))?\s*(?:please|pls|plz)?\W*$", re.I)
_YN_START = re.compile(r"^\W*(?:please |so |and |but |ok |okay )*(?:do|does|did|is|are|can|could|should|will|would|must|has|have|am)\b", re.I)
_NEED_Q = re.compile(r"\b(?:do|does|will|would|should) (?:i|we|you|it|my \w+) (?:really |actually |also |still )?(?:need|have to use|have to|must use)\b|\bmust i\b"
                     r"|\b(?:is|are) (?:it|they|this|that|the [\w\s().-]{1,45}?|a [\w\s().-]{1,45}?)\s*(?:block )?(?:needed|necessary|required|compulsory|mandatory|optional)\b|\bis it (?:needed|necessary|required|optional)\b", re.I)
_EXISTS_Q = re.compile(r"\bis there (?:a|an|any)\b[^?.!]{0,50}\bblocks?\b|\bare there (?:any )?blocks\b|\bdo(?:es)? (?:the |a |an )?[\w\s-]{1,40}?\s(?:have|has) (?:any |a |an )?blocks?\b", re.I)
_IFACE_Q = re.compile(r"\b(i2c|uart|analog|digital|usb)\b", re.I)
_CAN_CONNECT_Q = re.compile(r"\bcan i (?:connect|plug|wire|attach|hook)\b|\bis it possible to (?:connect|wire|attach)\b|\bdoes (?:the |a )?[\w\s().-]{1,40}? (?:work|connect) (?:with|to|on)\b", re.I)
_BLOCK_Q = re.compile(r"\b(?:what|how|explain|does|do|tell|describe|purpose|used for|for)\b", re.I)

_LESSON_WORDS = re.compile(r"\bled[ _]?[123]\b|\bheart ?rate\b|\bbpm\b|\bspo2\b|\boxygen\b|\bfinger\b|\boximeter\b|\blesson\b|\bprogram\b|\bthis project\b|\bour project\b", re.I)
GENERAL_CUE = re.compile(r"^\W*(?:what is|what are|what's|whats|what does [^?]{1,40} mean|define|explain|how does [^?]{1,50} work|how do [^?]{1,50} work|why (?:do|does|is|are)|"
                         r"difference between|meaning of|tell me about|what do you mean by|can you explain)\b", re.I)
GENERAL_TOPIC = re.compile(r"\b(?:spo2|sp02|oxygen saturation|blood oxygen|oxygen|bpm|heart ?rate|heartbeat|pulse|i2c|i²c|uart|serial|gpio|led|leds|relay|micropython|python|iot|aiot|iiot|"
                           r"internet of things|gateway|cloud|sensor|sensors|esp32|block coding|block programming|variable|variables|loop|if else|voltage|current|resistor|sda|scl|pins?|wires?|ground|vcc|gnd|pwm|adc|breadboard|circuit|"
                           r"infrared|photodetector|light|reflection|refraction|signal|amplifier|baud|sleep|library|import|print|function|conditions?)\b", re.I)


class AppKB:
    def __init__(self, k: Knowledge) -> None:
        self.k = k
        self.apps = k.applications
        self._strong: list[tuple[re.Pattern, str, str]] = []
        self._weak: list[tuple[re.Pattern, str]] = []
        self._single_words: dict[str, tuple[str, str]] = {}
        self._build()
        self.faq = FaqIndex(list(k.faq.values()))

    # ------------------------------------------------------------------ detection
    def _add(self, alias: str, kind: str, ident: str) -> None:
        a = norm(alias)
        if len(a) >= 3:
            self._strong.append((re.compile(rf"(?<![a-z0-9]){re.escape(a)}s?(?![a-z0-9])"), kind, ident))
            if " " not in a and len(a) >= 6:
                self._single_words[a] = (kind, ident)

    def _build(self) -> None:
        for a in self.apps.values():
            for al in [a.title, *a.aliases]:
                self._add(al, "application", a.id)
            self._weak += [(re.compile(rf"(?<![a-z0-9]){re.escape(norm(w))}s?(?![a-z0-9])"), a.id) for w in a.weak_aliases]
        for s in self.k.sensors.values():
            for al in [s.name, *s.aliases]:
                self._add(al, "sensor", s.id)
        for b in self.k.blocks.values():
            if b.order:  # block sheet entries are found by _block_catalog_answer (titles repeat across sensors: "Get Temperature")
                continue
            for al in [b.title, *b.aliases]:
                self._add(al, "block", b.id)
        self._build_palette()
        for kit in self.k.kits.values():
            for al in [kit.name, *kit.aliases]:
                self._add(al, "kit", kit.id)
        self._strong.sort(key=lambda t: -len(t[0].pattern))

    # ------------------------------------------------------------------ block palette (the block sheet)
    def _build_palette(self) -> None:
        self._sheet = sorted((b for b in self.k.blocks.values() if b.order), key=lambda b: b.order)
        self._cats: dict[str, list[str]] = {}        # category -> sub-categories in sheet order ("" = the category has blocks of its own)
        for b in self._sheet:
            if b.sub_category not in self._cats.setdefault(b.category, []):
                self._cats[b.category].append(b.sub_category)
        self._cat_alias = {"functions": "Functions", "function": "Functions", "logic": "Logic", "mobile": "Mobile", "loops": "Loops", "loop": "Loops",
                           "math": "Math", "text": "Text", "variables": "Variables", "variable": "Variables", "common actions": "Common Actions-ESP32",
                           "common action": "Common Actions-ESP32", "common": "Common Actions-ESP32"}
        self._cat_alias = {a: c for a, c in self._cat_alias.items() if c in self._cats}
        self._sub_names: dict[str, str] = {}          # normalised sub-category / sensor name -> sub-category
        for b in self._sheet:
            if b.sub_category:
                self._sub_names[norm(b.sub_category)] = b.sub_category
                self._sub_names[norm(re.sub(r"\s*(?:sensor|display|board|controller)$", "", b.sub_category, flags=re.I))] = b.sub_category
        self._sub_names.pop("pulse oximeter", None)  # handled through the sensor entity (three versions)
        self._sub_names.pop("motor", None)

    def _subs_for(self, e: Entities, msg: str) -> list[str]:
        """The block sub-categories a message is about: through a detected sensor, or by the sub-category's own name."""
        subs: list[str] = []
        for sid in e.sensors:
            for b in self._sheet:
                if b.sensor == sid and b.sub_category not in subs:
                    subs.append(b.sub_category)
        t = norm(msg)
        for name, sub in sorted(self._sub_names.items(), key=lambda kv: -len(kv[0])):
            m = re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", t) if len(name) >= 3 else None
            if m and sub not in subs:
                short = name != norm(sub)  # "sound" for "Sound Sensor": not when a task verb comes first ("play a sound", "detect motion")
                if short and re.search(r"\b(?:play|make|detect|measure|read|sense|check|find|monitor|control|show|display|turn|rotate|move|catch|know)\b", t[:m.start()]):
                    continue
                subs.append(sub)
        return subs

    @staticmethod
    def _place(b) -> str:
        return f"{b.category} > {b.sub_category}" if b.sub_category else b.category

    def _group(self, cat: str, sub: str):
        return [b for b in self._sheet if b.category == cat and b.sub_category == sub]

    @staticmethod
    def _md_list(bl) -> str:
        """Numbered list for the chat: bold block name, then what it does."""
        return "\n".join(f"{i}. **{b.title}**: {b.description}" for i, b in enumerate(bl, 1))


    def find_blocks(self, msg: str, e: Entities) -> list:
        """Blocks of the sheet named in the message: the title as a phrase, or all its meaningful words."""
        t = " " + norm(msg) + " "
        stop = {"on", "off", "a", "an", "the", "at", "as", "of", "to", "in", "for", "with", "from", "and", "or", "pin", "value", "set", "sensor", "block", "blocks"}
        hits, partial = [], []
        for b in self._sheet:
            nt = norm(re.sub(r"\(.*?\)", " ", b.title))
            if len(nt) < 3:
                continue
            if f" {nt} " in t or any(f" {norm(al)} " in t for al in b.aliases):
                hits.append((2, len(nt), b))
                continue
            words = [w for w in nt.split() if w not in stop]
            if len(words) >= 2 and all(f" {w} " in t for w in words):
                hits.append((1, len(nt), b))
            elif len(words) >= 3:  # most of the title's words ("calculate co value" for "Calculate CO value in ppm"): only used when nothing matches fully and one block stands out
                got = sum(f" {w} " in t for w in words)
                if got >= 2 and got / len(words) >= 0.6:
                    partial.append((got / len(words), got, b))
        if not hits and partial:
            partial.sort(key=lambda x: (-x[0], -x[1]))
            if len(partial) == 1 or partial[0][0] > partial[1][0]:
                return [partial[0][2]]
        if not hits:
            return []
        best = max(h[0] for h in hits)
        hits = [h for h in hits if h[0] == best]
        longest = max(h[1] for h in hits)
        out = [h[2] for h in hits if h[1] >= longest - 12]  # a longer title ("Get Climate Sensor Value from Pin") beats the short one it contains
        if len(out) > 1:  # the full title including its parentheses, "Set Buzzer (named) as Output at Pin", beats its plain sibling
            exact = [b for b in out if f" {norm(b.title)} " in t]
            out = exact or out
        subs = self._subs_for(e, msg)
        narrowed = [b for b in out if b.sub_category in subs]
        return narrowed or out

    def _block_catalog_answer(self, msg: str, e: Entities) -> AppAnswer | None:
        """Where a block is, which blocks a category / sensor has, and what a block does, from the block sheet (0 tokens)."""
        if not self._sheet or not re.search(r"\bblocks?\b|\bblock codes?\b|\btoolbox\b|\bpalette\b", msg, re.I) or _CODE.search(msg) and self.k.blocks and e.blocks:
            return None
        src = ["Block sheet"]
        total = len(self._sheet)
        # 0) a request for the code behind a block: the sheet has none, so the answer is fixed ("block code" alone means "blocks", not Python)
        if _CODE_WORDS.search(msg) and not e.blocks:
            bl = self.find_blocks(msg, e)
            if not bl:
                own = self.detect(msg)
                bl = [b for sub in self._subs_for(own, msg) for b in self._group(self._sheet_cat(sub), sub)]
            if bl:
                return self._block_code_answer(bl)
        # 1a) ALL the blocks: the whole sheet in palette order, whatever the last topic was (3 Dec: "list all the blocks" got one ESP Camera block)
        if _ALL_BLOCKS.search(msg) and not self.detect(msg).sensors and not self._cat_named(msg):
            parts = []
            for c, subs in self._cats.items():
                if subs == [""]:
                    bl = self._group(c, "")
                    parts.append(f"**{c}** ({len(bl)} blocks)\n\n" + "; ".join(b.title for b in bl))
                else:
                    n = sum(len(self._group(c, x)) for x in subs)
                    parts.append(f"**{c}** ({n} blocks)\n\n" + "\n".join(f"- **{x}**: " + "; ".join(b.title for b in self._group(c, x)) for x in subs))
            return AppAnswer("blocks", f"Here are all {total} blocks of the block editor, grouped as in the palette:\n\n" + "\n\n".join(parts)
                             + "\n\nAsk me about any block to see where it is and what it does.", src)
        # 1) what exists at all
        if re.search(r"\bhow many\b[^?.!]{0,30}\bblocks?\b|\b(?:categories|groups|sections|drawers)\b[^?.!]{0,30}\bblocks?\b|\bblocks?\b[^?.!]{0,30}\b(?:categories|groups|sections|drawers)\b|\bwhat (?:kinds?|types?) of blocks\b", msg, re.I) and not self._subs_for(e, msg):
            lines = []
            for c, subs in self._cats.items():
                if subs == [""]:
                    lines.append(f"- **{c}**: {len(self._group(c, ''))} blocks")
                else:
                    lines.append(f"- **{c}**: {sum(len(self._group(c, x)) for x in subs)} blocks, in {len(subs)} groups (one per sensor or device)")
            return AppAnswer("blocks", f"**The block editor has {total} blocks** in these categories:\n\n" + "\n".join(lines)
                             + "\n\nAsk me about a category (for example ‘Math’) or a sensor (for example ‘the buzzer’) and I will list its blocks.", src)
        # 2) where is a block / what does a block do
        named = self.find_blocks(msg, e)
        where_q = re.search(r"\bwhere\b|\bwhich (?:category|group|section|drawer|menu|sub-?category)\b|\bwhat (?:category|group|section|drawer)\b|\b(?:find|found|locate|located|situated|under|belongs?)\b", msg, re.I)
        what_q = _BLOCK_Q.search(msg) or where_q or _NEED_Q.search(msg)
        if named and what_q:
            subs = {b.sub_category for b in named}
            if len(named) > 1 and len(subs) == 1:
                return AppAnswer("blocks", f"**{len(named)} blocks match.** They are all in **{self._place(named[0])}**:\n\n" + self._md_list(named), src, footer=PALETTE_FOOTER)
            if len(named) > 1 and len(subs) > 1:
                places = "\n".join(f"- {self._place(b)}" for b in named)
                text = f"**{named[0].title}** exists in {len(named)} places:\n\n{places}\n\nTell me which sensor you mean and I will show you that block."
                return AppAnswer("block", text, src)
            b = named[0]
            grp = self._group(b.category, b.sub_category)
            idx = grp.index(b) + 1
            where_line = f"**{b.title}** is in **{self._place(b)}** (block {idx} of {len(grp)} in that group)."
            asks_what = bool(re.search(r"\bwhat\b|\bexplain\b|\bdescribe\b|\bpurpose\b|\bused for\b|\bhow (?:does|do|is|to)\b|\bmeaning\b", msg, re.I))
            asks_group = bool(re.search(r"\bgroup\b|\border\b|\bnext\b|\bafter\b|\bbefore\b|\bwith it\b|\balongside\b|\bsiblings?\b", msg, re.I))
            if where_q and not asks_what:
                text = where_line
            elif asks_what and not where_q:
                text = f"**{b.title}**: {b.description}"
            else:
                text = f"{where_line}\n\n**What it does:** {b.description}"
            if asks_group and b.sub_category and len(grp) > 1:
                text += "\n\n**The group, in order:**\n\n" + "\n".join(f"{i}. " + (f"**{x.title}** (this one)" if x is b else x.title) for i, x in enumerate(grp, 1))
            return AppAnswer("block", text, [f"Block: {b.title}"])
        # 3) the blocks of one sensor / sub-category
        # a sensor carried over from the previous turn only counts for a real follow-up ("which blocks does it need?"), never for a message that asks about a block we could not find
        own = self.detect(msg)
        follow_up = bool(re.search(r"\b(?:it|its|that|this|them|those|these|same)\b", msg, re.I)) and not (where_q and re.search(r"\bblock\b", msg, re.I))
        subs = self._subs_for(own if own.sensors else (e if follow_up else own), msg)
        if subs and not self._cat_named(msg):
            bl = [b for sub in subs for b in self._group(self._sheet_cat(sub), sub)]
            names = " and ".join(subs)
            text = (f"**{names}**: {len(bl)} block{'s' if len(bl) != 1 else ''} (in the block editor under {self._sheet_cat(subs[0])} \u203a {subs[0]}).\n\n"
                    "In this order, from the top:\n\n" + self._md_list(bl))
            return AppAnswer("blocks", text, sources=[f"Blocks: {self._sheet_cat(subs[0])} > {n}" for n in subs])
        # 4) a whole category
        cat = self._cat_named(msg)
        if cat:
            bl = [b for b in self._sheet if b.category == cat]
            return AppAnswer("blocks", f"**{cat}**: {len(bl)} blocks, in the order they appear in the editor:\n\n" + self._md_list(bl), [f"Block category: {cat}"], footer=PALETTE_FOOTER)
        if _BLOCKS.search(msg) and not e.sensors and not named and not [w for w in norm(msg).split() if w not in self._TASK_STOP]:  # "Which blocks do I need?": which task or sensor?
            cats = "\n".join(f"- {c.replace('-ESP32', '')}" for c in self._cats if c != "Sensors-ESP32")
            return AppAnswer("blocks", f"**I know {total} blocks.** Which ones do you need?\n\n**Tell me a sensor**, for example ‘the buzzer’ or ‘the ultrasonic sensor’, or **a category**:\n\n{cats}\n- Sensors (one group per sensor)", src)
        # 5) which sensors have blocks
        if re.search(r"\bsensors?\b", msg, re.I) and re.search(r"\b(?:which|what|list|show|all)\b", msg, re.I) and not e.sensors:
            subs = [x for x in self._cats.get("Sensors-ESP32", []) if x]
            return AppAnswer("blocks", f"**{len(subs)} sensors and devices have blocks** (category Sensors-ESP32):\n\n" + ", ".join(subs) + "\n\nAsk me for the blocks of any one, for example ‘Which blocks do I need for the flame sensor?’", src)
        return None

    _TASK_STOP = frozenset("a an the to of for in on at is are do does i we you my me need needed use used using which what block blocks code want how can should would will "
                           "make get with and or it this that sensor sensors thing something program build create by from be as into when".split())

    def _carried_sensors(self, msg: str, e: Entities) -> list[str]:
        """Sensors the message is about: the ones it names; those carried over from the conversation only for a real follow-up ("it", "that sensor")."""
        own = self.detect(msg).sensors
        if own:
            return own
        return list(e.sensors) if re.search(r"\b(?:it|its|that|this|them|those|these|same)\b", msg, re.I) else []

    _FOLLOW_BLOCKS = re.compile(r"\b(?:explain|describe|tell me (?:more )?about|what (?:do|does)|how (?:do|does)|show)\b[^?.!]{0,30}\b(?:those|these|them|the above|that)\b[^?.!]{0,15}\bblocks?\b"
                                r"|\b(?:explain|describe)\s+(?:those|these|them)\b", re.I)

    def follow_up(self, message: str, previous_user: str) -> AppAnswer | None:
        """"Explain those blocks": the blocks of the previous palette answer again, each with what it does (0 tokens)."""
        if not self._sheet or not previous_user or not self._FOLLOW_BLOCKS.search(message):
            return None
        r = self.answer(previous_user, self.detect(previous_user), Entities())
        return r if r and r.kind in ("blocks", "block") else None

    # ---- wiring hazards: tell the student to stop / not to do it, then show the correct wiring ----------------------------
    def _qualified(self, message: str) -> bool:
        """A negated / qualified message. A qualifier word that is part of a block's own title ("the Not block") does not count."""
        text = message
        for b in self._sheet:
            if _QUALIFIED.search(b.title):
                plain = re.sub(r"\(.*?\)", "", b.title).strip()
                text = re.sub(r"(?i)\b" + re.escape(plain) + r"\b(?=\s+blocks?\b)|(?<=the )" + re.escape(plain) + r"\b", " ", text)
        return bool(_QUALIFIED.search(text))

    def hazard_answer(self, message: str, e: Entities) -> AppAnswer | None:
        found = detect_hazard(message)
        if not found:
            return None
        hz, is_question = found
        if is_question:
            head, body = "## \u26d4 No, do not do this", hz.never
        elif hz.fire:
            head, body = "## \u26d4 Get away and tell an adult now", hz.fix
        elif hz.id == "shock":
            head, body = "## \u26d4 Tell an adult right now", hz.fix
        else:
            head, body = "## \u26d4 Stop! Unplug the power now", hz.fix
        out = [head, body]
        sensors = [self.k.sensors[x] for x in e.sensors if x in self.k.sensors and self.k.sensors[x].kit_connections]
        if hz.id in ("short_circuit", "power_to_signal", "overvoltage"):
            if sensors:
                connect, _src = self._guide_connect(sensors[0], e.kits)
                out += [f"### The correct wiring for the {sensors[0].name.split(' (')[0]}", connect]
            else:
                out += ["### The simple rule", "- **GND** \u2192 GND (ground) only\n- **VCC** \u2192 the voltage written for your sensor (3.3V or 5V)\n- **Signal / data wire** \u2192 a GPIO pin\n\nTell me which sensor you use and I will show its exact wiring."]
        return AppAnswer("safety_stop", "\n\n".join(out), ["Safety rules"], grounded=True)

    # ---- yes / no questions: the verdict first, then the details -------------------------------------------------------
    @staticmethod
    def _lower_first(t: str) -> str:
        return t[:1].lower() + t[1:] if t and not t[:2].isupper() else t

    def _need_verdict(self, b) -> str:
        """"Do I need the X block?" from the block's group and purpose (the sheet does not say 'required', so this follows how the group is built)."""
        t, d = b.title, b.description.rstrip(".")
        if b.category != "Sensors-ESP32" and b.title not in ("Start", "Use [Sensor]"):
            return f"**It depends.** Use the {t} block only if your program needs it: {self._lower_first(d)}."
        if t == "Start":
            return f"**No.** {d}."   # the course owner: Start is for the reader, the code works without it
        if t.startswith("Use ["):
            return f"**Yes.** {d}."
        if "several" in d or "(named)" in t:
            return f"**No, not for a single device.** {d}. The simpler block in the same group does the job for one."
        if re.match(r"(?:Set |Initialize|Take Picture)", t):
            return f"**Yes.** This is the set-up block of the group: {self._lower_first(d)}. The other blocks of the group need it first."
        if t.startswith("Calculate") or "Calculate" in t:
            return f"**Yes.** {d}. Put it before the block that gets the result."
        if re.match(r"(?:Get|Read)\b", t):
            return f"**Yes, if you want the reading.** {d}."
        return f"**It depends on your project.** {d}."

    def _yes_no_lead(self, msg: str, e: Entities) -> str | None:
        """One line that answers a yes/no question, or None when the files cannot decide it."""
        # a) "Do I need the Calculate Distance block?"
        if self._sheet and _NEED_Q.search(msg):
            named = self.find_blocks(msg, e)
            if named and len({b.sub_category for b in named}) == 1:
                verdicts = [self._need_verdict(b) for b in named]
                if len({v.split("**")[1] for v in verdicts}) == 1:
                    b0 = named[0]
                    grp = self._group(b0.category, b0.sub_category)
                    return verdicts[0] + f"\n\n**Where:** {self._place(b0)} (block {grp.index(b0) + 1} of {len(grp)})."
        # b) "Is there a block for the buzzer?" / "Does the LoRa have blocks?"
        if self._sheet and _EXISTS_Q.search(msg):
            subs = self._subs_for(self.detect(msg), msg)
            if subs:
                n = sum(len(self._group(self._sheet_cat(x), x)) for x in subs)
                titles = ", ".join(b.title for x in subs for b in self._group(self._sheet_cat(x), x))
                return f"**Yes.** The {' and '.join(subs)} has {n} block{'s' if n != 1 else ''} in the block editor: {titles}."
        sensors = [self.k.sensors[x] for x in dict.fromkeys([*self.detect(msg).sensors, *e.sensors]) if x in self.k.sensors]
        # b2) "Can I power it with 3.3V?": decided by the sensor's VCC rows in the kit data
        vm = _POWER_YN.search(msg)
        if vm and sensors:
            verdict = self._voltage_verdict(sensors[0], vm.group(1))
            if verdict:
                return verdict
        # c) "Does the pulse oximeter use I2C?"
        m = _IFACE_Q.search(msg)
        if m and sensors and re.match(r"^\W*(?:do|does|is|are)\b", msg, re.I):
            s0, want = sensors[0], m.group(1)
            have = {s0.interface.lower(), *(kc.interface.lower() for kc in s0.kit_connections if kc.interface)} - {"none", "-", ""}
            if have:
                if want.lower() in have:
                    per_kit = "; ".join(f"{self._kit_short(kc.kit)}: {kc.interface}" for kc in s0.kit_connections if kc.interface)
                    return f"**Yes.** The {s0.name.split(' (')[0]} uses {want.upper() if want.lower() in ('i2c', 'uart', 'usb') else want.lower()}" + (f" ({per_kit})." if len(have) > 1 and per_kit else ".")
                return f"**No.** The {s0.name.split(' (')[0]} uses {', '.join(sorted(h.upper() if h in ('i2c', 'uart', 'usb') else h for h in have))}, not {want.upper() if want.lower() in ('i2c', 'uart', 'usb') else want.lower()}."
        # d) "Can I connect the ultrasonic sensor to the ESP32 kit?"
        if sensors and _CAN_CONNECT_Q.search(msg) and sensors[0].kit_connections:
            s0, kits = sensors[0], self.detect(msg).kits
            have = [kc.kit for kc in s0.kit_connections]
            if kits:
                if kits[0] in have:
                    return f"**Yes.** The {s0.name.split(' (')[0]} is documented for the {self._kit_short(kits[0])}."
                return f"**I can't confirm that.** The {s0.name.split(' (')[0]} has no documented connection for the {self._kit_short(kits[0])}."
            return f"**Yes.** The {s0.name.split(' (')[0]} is documented for: " + ", ".join(self._kit_short(k) for k in have) + "."
        return None

    def _sheet_cat(self, sub: str) -> str:
        return next((b.category for b in self._sheet if b.sub_category == sub), "")

    def _cat_named(self, msg: str) -> str | None:
        t = norm(msg)
        for alias, cat in sorted(self._cat_alias.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"(?<![a-z0-9]){alias}(?![a-z0-9])[^?.!]{{0,12}}(?:category|blocks?|drawer|group|section)|(?:category|drawer|group|section)\s+{alias}\b|\b{alias}\s+blocks?\b", t):
                return cat
        return None

    def detect(self, text: str) -> Entities:
        t = norm(text)
        e, taken = Entities(), []
        for pat, kind, ident in self._strong:
            m = pat.search(t)
            if m and not any(s < m.end() and m.start() < en for s, en in taken):
                taken.append((m.start(), m.end()))
                getattr(e, kind + "s").append(ident)
        words = re.findall(r"[a-z0-9.]+", t)
        # a name split in two ("ultra sonice", "ultra sonik"): the joined pair must match a name that STARTS like its first word, so
        # "read pulseoximeter" (a block title) or "pulseoximeter data" never adds a sensor
        pairs = [(a + b, a) for a, b in zip(words, words[1:]) if len(a) >= 3 and len(b) >= 3 and not any(a.startswith(w) for w in self._single_words)]
        for tok, first in [*((x, None) for x in re.findall(r"[a-z0-9.]{6,}", t)), *pairs]:  # typos: "oxymeter", "pulseoximter"
            known = tok if tok in self._single_words else next((w for w in self._single_words if tok.startswith(w)), None)
            if known and first is None:
                continue   # a whole word: the patterns above already matched it
            if not known:
                close = difflib.get_close_matches(tok, list(self._single_words), n=1, cutoff=0.84)
                known = close[0] if close else None
            if known and (first is None or (len(known) >= 6 and known.startswith(first[:4]))):
                kind, ident = self._single_words[known]
                if ident not in getattr(e, kind + "s"):
                    getattr(e, kind + "s").append(ident)
        for pat, app_id in self._weak:
            if pat.search(t) and app_id not in e.weak:
                e.weak.append(app_id)
        return e

    def about_lesson(self, e: Entities) -> bool:
        """The message names the application, one of its blocks, its sensor, or a lesson word (LED, SpO2...)."""
        return bool(e.applications or e.blocks or e.weak or (set(e.sensors) & self._lesson_sensors()))


    def default_app(self) -> str | None:
        return next(iter(self.apps)) if len(self.apps) == 1 else None

    def app_label(self, e: Entities) -> str:
        a = (e.applications or e.weak or [self.default_app()])[0]
        return self.apps[a].title if a in self.apps else ""

    # ------------------------------------------------------------------ routing helpers
    def claims(self, message: str, e: Entities, recent: Entities | None = None) -> bool:
        """A message that names a generic gateway device ("LED") but is clearly about the lesson ("LED 2", "heart rate", "the program"),
        or follows a conversation about the lesson ("what about the LED?")."""
        return bool(e.weak and (_LESSON_WORDS.search(message) or (recent is not None and recent.strong)))

    _NOT_PHENOMENON = frozenset("sensor sensors module modules kit board controller gateway display motor pump input output analog digital block blocks code program "
                                "pins wires wire wiring connect connection application project lesson ground power supply".split())

    def is_rewrite_request(self, message: str, e: Entities) -> bool:
        """"simplify it", "explain that again", "give me an example", "shorter please": the student wants the PREVIOUS ANSWER reworked.
        Only short messages that name nothing new (no sensor, kit, block, wiring)."""
        if e.strong or e.sensors or len(message.split()) > 12:
            return False
        if re.search(r"\b(?:connect\w*|wir(?:e|ing)|pins?|blocks?|code|gpio)\b", message, re.I):
            return False
        return bool(_REWRITE_Q.search(message) or (_EXAMPLE_FU.search(message) and not re.fullmatch(r"\W*(?:one|an?|any|some|more)\W*", message, re.I)))

    def explain_target(self, message: str, e: Entities, recent: Entities) -> str | None:
        """"How does the ultrasonic sensor measure distance?", "now explain the same concept in detail and how can I read the distance in centimetres":
        the sensor whose working principle, formula and calculation is asked (from the message, or the one just discussed)."""
        if not _CALC_Q.search(message):
            return None
        if _WIRING.search(message) and not re.search(r"\bformula\b|\bcalculat\w*|\bconvert\w*|\bunits?\b|\bin detail\b|\bconcept\b|\bprinciple\b", message, re.I):
            return None   # a wiring question
        named = [x for x in e.sensors if x in self.k.sensors]
        if not named:   # "the logic of calculate distance": a block of one sensor names that sensor
            m = norm(message)
            named = list(dict.fromkeys(b.sensor for b in self._sheet if b.sensor and len(norm(b.title.split(" (")[0])) >= 8
                                       and norm(b.title.split(" (")[0]) in m))
        if not named and re.search(r"\b(?:same|that|it|this|those|concept|sensor)\b", message, re.I):
            named = [x for x in recent.sensors if x in self.k.sensors]
        named = [x for x in named if self.k.sensors[x].working or self.k.sensors[x].description]
        return named[0] if named else None

    def names_sheet_block(self, message: str) -> bool:
        """The message names a block of the palette ("what does the Repeat n times block do")."""
        m = norm(message)
        return any(len(t) >= 6 and t in m for t in (norm(b.title.split(" (")[0]) for b in self._sheet))

    def bare_word_sensor(self, message: str) -> str | None:
        """"alcohol", "the ultrasonic?": one distinctive word of exactly one sensor's name, and nothing else (30 Nov: "alcohol" went to the
        router, which merged it with the previous questions)."""
        t = re.sub(r"\b(?:the|a|an|and|so|ok|okay|please)\b", " ", norm(message)).strip()   # not "what about X": that is a follow-up
        if not t or " " in t or len(t) < 3:
            return None
        hits = {sid for sid, s in self.k.sensors.items() if s.kit_connections and norm(s.name).split()[:1] == [t]}
        return next(iter(hits)) if len(hits) == 1 else None

    def is_bare_name(self, message: str, e: Entities) -> bool:
        """"Alcohol sensor", "the ultrasonic sensor?": only a sensor name, no question about it."""
        if not e.sensors or len(message.split()) > 5:
            return False
        t = norm(message)
        for sid in e.sensors:
            s = self.k.sensors[sid]
            for a in sorted({s.name, *s.aliases, s.name.split(" (")[0], s.name.split()[0]}, key=len, reverse=True):
                t = re.sub(rf"(?<![a-z0-9]){re.escape(norm(a))}(?![a-z0-9])", " ", t)
        return not re.sub(r"\b(?:the|a|an|sensor|module|about|please|ok|okay|and|so)\b", " ", t).strip()

    @staticmethod
    def is_example_request(message: str) -> bool:
        """"example", "give one example", "another one": one new example of the previous answer, not the whole answer again."""
        return bool(_EXAMPLE_FU.search(message))

    def record_wants_wiring(self, message: str, e: Entities) -> bool:
        """Does the model need the wiring rows of the sensor record? Not for "Alcohol sensor" (a bare name) or "what is it used for /
        give an example of its usage" (unless the question also asks about pins or wiring)."""
        if self.is_bare_name(message, e):
            return False
        return bool(_WIRING.search(message) or _NEEDS_WIRING.search(message))

    def faq_answer(self, message: str, e: Entities) -> AppAnswer | None:
        """A question Grovator's own question sheets cover word for word: that sheet answer, 0 tokens."""
        m = self.faq.match(message)
        if m is None or self._other_sensor(m, e):
            return None
        return AppAnswer("faq", render_faq(m), [f"Grovator FAQ > {m.id}"])

    def faq_note(self, message: str, e: Entities) -> str:
        """The nearest sheet answers for a looser wording, as notes for the model (never one about a different sensor)."""
        rel = [x for x in self.faq.related(message) if not self._other_sensor(x, e)]
        if not rel:
            return ""
        lines = [f"- Q: {x.q}\n  A: {x.a}" + (f"\n  Blocks: {'; '.join(x.blocks)}" if x.blocks else "") for x in rel]
        return ("GROVATOR FAQ (Grovator's own answers: use the ones that answer the question, ignore the rest, keep block names exactly as written):\n"
                + "\n".join(lines) + "\n\n")

    def _other_sensor(self, entry, e: Entities) -> bool:
        """The student names a sensor this entry is not about ("read a flame sensor" vs the IR sensor entry)."""
        named = set(self.detect(entry.q + " " + " ".join(entry.blocks)).sensors)
        return bool(named and set(e.sensors) - named)

    def editor_howto(self, message: str, e: Entities) -> AppAnswer | None:
        """How to write / run / save a program: what the platform notes say, and an honest "not documented" for the steps."""
        if not _EDITOR_HOWTO.search(message) or e.sensors or e.blocks:
            return None
        text = ("### Writing a program in the block editor\n\n"
                "- The block editor is built into your course: after a lesson's slides and videos, a practice window opens where you build the program with blocks.\n"
                "- Your programs run in the cloud.\n"
                "- The base blocks (functions, logic, loops, math, text, variables) are the same for both kits; the sensor blocks change with your kit.\n\n"
                "I don't have the exact steps for running, saving or sharing a program yet, so I won't guess. Follow your lesson's instructions or ask your teacher.\n\n"
                "I can tell you which blocks a sensor needs, where a block is in the palette, or how to connect a sensor.")
        return AppAnswer("editor_howto", text, ["Grovator platform notes"], grounded=True)

    def fix_near_block_names(self, text: str, about: str = "") -> str:
        """A block name the model got almost right is replaced by the real block-sheet title (close match only): by spelling, or by
        words when the name has the same verb and most of its words in one block of a sensor this chat is about."""
        titles = list(dict.fromkeys(b.title for b in self._sheet))
        low = {t.lower(): t for t in titles}
        verb = lambda s: {"read": "get"}.get(s.split()[0].lower(), s.split()[0].lower()) if s.split() else ""   # noqa: E731
        for name in self.unknown_block_names(text):
            same = [t for t in low if verb(t) == verb(name)]   # "Set X" never becomes "Get X": that is another block
            m = difflib.get_close_matches(name.lower(), same, n=1, cutoff=0.8)
            if m:
                text = text.replace(name, low[m[0]])
                continue
            nw = set(norm(name).split()) - {"the", "a", "an", "of", "from", "to", "at", "block", "pin", "value", "sensor"}
            named = set(self.detect(f"{about} {text}").sensors)   # blocks of the sensors this chat names, not of a look-alike sensor
            pool = list(dict.fromkeys(b.title for b in self._sheet if b.sensor in named and verb(b.title) == verb(name)))
            scored = sorted(((len(nw & set(norm(t).split())), t) for t in pool), reverse=True)
            if nw and scored and scored[0][0] / len(nw) >= 0.6 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
                text = text.replace(name, scored[0][1])
        return text

    def unknown_block_names(self, text: str) -> list[str]:
        """Block names in an answer that are not in the block sheet (nor a palette category / sensor group)."""
        if not self._sheet:
            return []
        titles = [norm(b.title) for b in self._sheet]
        with_blocks = {b.sensor for b in self._sheet if b.sensor}   # "the DHT11 block" = that sensor's blocks; a pump has none, so "Water Pump block" stays unknown
        sensor_names = {norm(x) for sid, sn in self.k.sensors.items() if sid in with_blocks for x in (sn.name, sn.name.split(" (")[0], *sn.aliases)}
        known = set(titles) | sensor_names | {norm(c) for c in self._cats} | {norm(x) for subs in self._cats.values() for x in subs if x} | set(self._sub_names) | set(self._cat_alias)
        bad: list[str] = []
        for m in [*_BLOCK_REF.finditer(text), *_BLOCK_ARROW.finditer(text)]:
            name = next((g for g in m.groups() if g), "").strip(" .:")
            n = re.sub(r"\s*\b(?:block|blocks)$", "", norm(name)).strip()
            if not n or n in known:
                continue
            # "Calculate Distance" for "Calculate Distance (Logic)" is real; "Number -> Text" is not real just because "Number" is a block
            if any(n in t for t in titles if len(n) >= 4) or any(t in n and len(t) >= 0.7 * len(n) for t in titles if len(t) >= 6):
                continue
            if name not in bad:
                bad.append(name)
        return bad

    def block_titles_for(self, text: str, limit: int = 30) -> list[str]:
        """Real block titles for the sensors / sensor groups a text is about (for a strict retry)."""
        e = self.detect(text)
        subs = self._subs_for(e, text)
        out = [b.title for b in self._sheet if b.sub_category in subs]
        return list(dict.fromkeys(out))[:limit]

    def capability(self, message: str) -> tuple[str, list[str]] | None:
        """"which sensors measure distance", "which one of these detects gas": (what is asked, the sensors whose own description says so).
        None when the message is not such a question. An empty list means no description matched (the model then picks from the parts list)."""
        m = _CAPABILITY.search(message)
        if not m:
            return None
        what = re.sub(r"\b(?:out of|from|of|in|among)\s+(?:these|them|those|the (?:kit|list|sensors?))\b|\b(?:in (?:the|my|our) kit)\b", " ", m.group("what"), flags=re.I)
        words = [w for w in re.findall(r"[a-z]+", what.lower()) if w not in _CAP_STOP]
        if not words:
            return None
        keys = [_CAP_SYN.get(w, w) for w in words]
        stems = [k[:6] if len(k) > 6 else k for k in keys]
        found = []
        outputs_only = bool(_OUTPUT_VERB.match(m.group("verb")))
        for sid, sn in self.k.sensors.items():
            if not sn.kit_connections or (outputs_only and sn.category != "Output"):
                continue
            text = f"{sn.name} {sn.working or ''} {sn.description or ''}".lower()
            if all(re.search(r"\b" + re.escape(st), text) for st in stems):
                found.append(sid)
        return " ".join(words), found

    def capability_answer(self, what: str, found: list[str]) -> AppAnswer:
        """The sensors whose description says they do it: name + the first sentence of what it is (0 tokens)."""
        def line(sid: str) -> str:
            sn = self.k.sensors[sid]
            return f"**{sn.name}**: " + re.split(r"(?<=[.!?])\s+", (sn.working or sn.description).strip())[0]
        text = line(found[0]) if len(found) == 1 else f"Sensors in the kit for {what}:\n\n" + "\n".join(f"- {line(x)}" for x in found[:8])
        return AppAnswer("catalog", text, [f"{self.k.sensors[x].name} > Sensor details" for x in found[:8]])

    def sensors_for_project(self, text: str, limit: int = 3) -> list[str]:
        """The sensors whose own description mentions what a project is for ("tremor detector" -> vibration -> the Vibration Sensor)."""
        best: dict[str, str] = {}   # one sensor per description word: the one whose NAME says it, else the first that mentions it
        for w in re.findall(r"[a-z]+", text.lower()):
            named_word = len(w) >= 5 and any(sn.kit_connections and sn.name.lower().startswith(w) for sn in self.k.sensors.values())   # "alcohol free zone": the Alcohol Sensor
            for key in _PROJECT_SYN.get(w, (w,) if (w in ("buzzer", "pump", "servo", "relay") or named_word) else ()):
                stem = key[:6] if len(key) > 6 else key
                cands = [sid for sid, sn in self.k.sensors.items() if sn.kit_connections
                         and re.search(r"\b" + re.escape(stem), f"{sn.name} {sn.working or ''} {sn.description or ''}".lower())]
                named = [sid for sid in cands if stem in self.k.sensors[sid].name.lower()]
                if cands and key not in best:
                    best[key] = (named or cands)[0]
        return list(dict.fromkeys(best.values()))[:limit]

    def ideas_parts(self, answer: str) -> AppAnswer | None:
        """"how do I create these projects?" after a list of ideas: each idea's parts and the blocks those parts use (0 tokens). The ideas are
        the numbered / bulleted lines of the previous answer that start with a title; the parts are the sensors each line names."""
        items = []
        for line in answer.split("\n"):
            m = re.match(r"^\s*(?:\d{1,2}[.)]|[-*\u2022])\s+\**([^:*\n]{3,70}?)\**\s*[:\u2013-]\**\s*(.+)$", line)
            if not m:
                continue
            ids = list(dict.fromkeys(x for x in self.detect(line).sensors if x in self.k.sensors and self.k.sensors[x].kit_connections))
            if ids:
                items.append((m.group(1).strip(" *"), ids))
        if len(items) < 2:
            return None
        known = {b.title for b in self._sheet}
        general = [t for t in ("Start", "Repeat while / until", "If ... do") if t in known]
        out, srcs = ["Here is what each project uses:"], []
        for i, (title, ids) in enumerate(items[:4], 1):
            blocks = [t for sid in ids for t in self._key_blocks(sid)]
            out.append(f"**{i}. {title}**\n- Parts: " + ", ".join(self.k.sensors[x].name for x in ids) + ", ESP32 kit"
                       + "\n- Blocks: " + ", ".join(dict.fromkeys([*general[:1], *blocks, *general[1:]])))
            srcs += [f"{self.k.sensors[x].name} > Sensor details" for x in ids]
        out.append("Tell me which one you want to build and I will go through it step by step.")
        return AppAnswer("blocks", "\n\n".join(out), list(dict.fromkeys(srcs)))

    _ORDINAL = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3, "three": 3, "fourth": 4, "4th": 4, "four": 4}

    def idea_choice(self, answer: str, message: str) -> list[str]:
        """"let's build the second one" / "build the automatic classroom lights" after a list of ideas: the sensors of THAT idea."""
        blocks: list[tuple[str, str]] = []   # (title, text of the idea)
        for line in answer.split("\n"):
            m = re.match(r"^\s*(?:\*\*)?(?:\d{1,2}[.)]|[-*\u2022])\s+\**(?:\d{1,2}[.)]\s*)?([^:*\n]{3,70}?)\**\s*(?:[:\u2013-]|$)", line)
            if m and (re.match(r"^\s*(?:\*\*)?\d", line) or not blocks):
                blocks.append((m.group(1).strip(" *"), line))
            elif blocks:
                blocks[-1] = (blocks[-1][0], blocks[-1][1] + "\n" + line)
        if len(blocks) < 2:
            return []
        msg = message.lower()
        pick = None
        for word, n in self._ORDINAL.items():
            if re.search(rf"\b(?:the )?{word}\b(?: one| idea| project)?", msg) and n <= len(blocks) and (word not in ("one", "two", "three", "four") or re.search(rf"\b(?:number|no\.?|idea|project) {word}\b", msg)):
                pick = blocks[n - 1]
                break
        if re.search(r"\b(?:last|final) (?:one|idea|project)\b", msg):
            pick = blocks[-1]
        if pick is None:   # by its title: the idea that shares the most title words with the message
            words = set(re.findall(r"[a-z]{4,}", msg))
            scored = sorted(((len(words & set(re.findall(r"[a-z]{4,}", t.lower()))), i) for i, (t, _) in enumerate(blocks)), reverse=True)
            if scored and scored[0][0] >= 1 and (len(scored) < 2 or scored[0][0] > scored[1][0]):
                pick = blocks[scored[0][1]]
        if pick is None:
            return []
        return list(dict.fromkeys(x for x in self.detect(pick[1]).sensors if x in self.k.sensors and self.k.sensors[x].kit_connections))[:3]

    def keep_real_block_steps(self, text: str, about: str = "") -> str:
        """A build guide's numbered steps must each name a real block: a near miss is corrected to the sheet's title, a step whose bold
        name is not a block ("**set up**", "**repeat**") is dropped, and the steps are renumbered."""
        known = {b.title.lower(): b.title for b in self._sheet}
        out = []
        for line in text.split("\n"):
            m = re.match(r"^(\s*\d{1,2}[.)]\s+)\*\*([^*]+)\*\*(.*)$", line)
            if m and m.group(2).strip().rstrip(":").lower() not in known:
                raw_name = m.group(2).strip().rstrip(":")
                full = [t for k, t in known.items() if k.startswith(raw_name.lower())]   # a short form of a real title: write the full title
                if len(full) == 1:
                    line = f"{m.group(1)}**{full[0]}**{m.group(3)}"
                else:
                    fixed = self.fix_near_block_names(f"**{raw_name}** block", about)
                    name = re.match(r"\*\*([^*]+)\*\*", fixed)
                    if name and name.group(1).lower() in known:
                        line = f"{m.group(1)}**{name.group(1)}**{m.group(3)}"
                    else:
                        continue
            out.append(line)
        return renumber("\n".join(out))

    def _key_blocks(self, sid: str) -> list[str]:
        """A part's main blocks: its first setup block ("Set ... at Pin") and its first two read / action blocks."""
        bl = [b.title for b in self._sheet if b.sensor == sid and "(named)" not in b.title]
        setup = [t for t in bl if t.lower().startswith("set ")][:1]
        return setup + [t for t in bl if t not in setup and not t.lower().startswith("set ")][:2]

    GENERAL_BLOCKS = ("Start", "Repeat while / until", "If ... do", "Comparison (=)", "Pause for n second(s)", "Print text")

    def build_notes(self, sensor_ids: list[str]) -> str:
        """Notes for a step-by-step build guide. BLOCKS first (the budget trims notes from the end; 1 Dec it cut Start / Repeat / If off a relay
        project): each part's key blocks and the general program blocks. Then each part, short: what it is and its first connections.
        Every name is a field of the knowledge files or a title of the block sheet."""
        parts, blocks = [], []
        for sid in sensor_ids[:4]:   # the model may choose up to 4 parts (3 Dec); the lead-in names exactly these
            sn = self.k.sensors[sid]
            kc = next((c for c in sn.kit_connections if c.kit == "esp32_kit"), sn.kit_connections[0] if sn.kit_connections else None)
            conn = ""
            if kc:
                roles = "; ".join(f"{p.pin} -> {p.connects_to}" for p in kc.pins[:3])
                conn = f" Connects to the {self._kit_short(kc.kit)} ({kc.interface or sn.interface}): {roles}."
            what = " ".join(re.split(r"(?<=[.!?:])\s+", (sn.working or sn.description).strip())[0].split()[:14]).rstrip(".:,;")
            if what.count("(") > what.count(")"):   # never end inside a bracket
                what = what[:what.rfind("(")].rstrip(" ,;")
            parts.append(f"- {sn.name} ({self._cat(sn)}): {what}.{conn}")
            blocks += self._key_blocks(sid)
        known = {b.title for b in self._sheet}
        general = [t for t in self.GENERAL_BLOCKS if t in known]
        return "BLOCKS: " + "; ".join(dict.fromkeys([*general[:1], *blocks, *general[1:]])) + "\n\nPARTS:\n" + "\n".join(parts)

    def part_menu(self) -> str:
        """Every kit part as "id|name|type", one per line: what the model chooses a project's parts from (it answers with ids)."""
        if not hasattr(self, "_part_menu"):
            self._part_menu = "\n".join(f"{sid}|{sn.name.split(' (')[0]}|{(sn.category or '').lower() if (sn.category or '') not in ('', '-') else 'module'}"
                                        for sid, sn in self.k.sensors.items() if sn.kit_connections)
        return self._part_menu

    def part_names(self) -> str:
        """Every sensor / module of the kits, as one short comma list (variants merged): what a problem-statement answer may build with."""
        if not hasattr(self, "_part_names"):
            out: list[str] = []
            for s in self.k.sensors.values():
                if not s.kit_connections:
                    continue
                n = re.sub(r"\s*\([^)]*\)|\b(?:Sensor|Module|Analog|V?2\.0|V2)\b", " ", s.name)
                n = re.sub(r"\s+", " ", n).strip(" -")
                if n and n.lower() not in (x.lower() for x in out):
                    out.append(n)
            self._part_names = ", ".join(out)
        return self._part_names

    def sensor_record_text(self, sensor_ids: list[str], kit_ids: list[str] | None = None, wiring: bool = True, limit: int = 2, blocks: bool = True) -> str:
        """The sensor record(s) as model context: what it is, its connection per kit (with the dataset's notes and warnings), the kit pin lists that
        apply, and its blocks. Nothing here is invented: every line is a field of knowledge/sensors/*.yaml or knowledge/kits/*.yaml."""
        out: list[str] = []
        for sid in sensor_ids[:limit]:
            s = self.k.sensors[sid]
            what = s.working or s.description
            if not blocks:   # an ideas question: one sentence of what it is is enough, and leaves room for the answer
                what = re.split(r"(?<=[.!?])\s+", what.strip())[0]
            lines = [f"SENSOR RECORD: {s.name} ({self._cat(s)}, {s.interface}).", f"What it is: {what}"]
            bl = [b for b in self._sheet if b.sensor == s.id]
            if bl and blocks:   # before the wiring: when a prompt must be cut to its budget, the end (pin lists) goes first
                lines.append("Blocks (ESP32 block editor): " + "; ".join(f"{b.title}: {b.description}" for b in bl))
            used: set[str] = set()
            for kc in (s.kit_connections if wiring else []):
                if kit_ids and kc.kit not in kit_ids:
                    continue
                used.add(kc.kit)
                pins = "; ".join(f"{p.pin} -> {p.connects_to}" for p in kc.pins) or "no pins listed"
                lines.append(f"Connection to the {self._kit_short(kc.kit)}" + (f" ({kc.interface})" if kc.interface and kc.interface.lower() not in ("none", "-") else "") + f": {pins}."
                             + (f" {kc.note}" if kc.note else "") + (f" Warning: {kc.warning}" if kc.warning else ""))
                kit = self.k.kits.get(kc.kit)
                rule = next((r for r in (kit.pin_rules if kit else []) if r.name == {"digital": "digital", "analog": "analog", "I2C": "i2c", "UART": "uart"}.get(kc.interface, "")), None)
                if rule:
                    lines.append(f"Pins of the {self._kit_short(kc.kit)} for this interface ({rule.name}): {', '.join(rule.pins)}.")
            if not used and wiring:
                lines.append("No connection to the asked kit is documented.")
            out.append("\n".join(lines))
        return "\n\n".join(out)

    def example_sensors(self, n: int = 5) -> list[str]:
        """Sensor names for a "which sensor do you mean?" question, taken from the sensor records."""
        return [s.name.split(" (")[0] for s in self.k.sensors.values() if s.kit_connections and s.name][: max(0, n)]

    def explain_notes(self, sensor_id: str) -> str:
        """What is DOCUMENTED about the sensor, without pins or wiring: the model explains the formula from general physics around it."""
        s = self.k.sensors[sensor_id]
        lines = [f"SENSOR NOTES: {s.name} ({self._cat(s)}).", f"Working (from the sensor list): {s.working or s.description}"]
        if s.how_it_measures:
            lines.append("How the block code measures: " + " ".join(s.how_it_measures))
        bl = [b for b in self._sheet if b.sensor == s.id]
        if bl:
            lines.append("Blocks: " + "; ".join(f"{b.title}: {b.description}" for b in bl))
        if s.variables:
            lines.append("Variables: " + ", ".join(s.variables))
        return "\n".join(lines)

    def is_platform_question(self, message: str, e: Entities) -> bool:
        """"Tell me about Grovator", "what is this platform?": about the platform itself, not a sensor, kit or page."""
        if e.strong or e.sensors or e.kits:
            return False
        if re.search(r"\b(?:connect\w*|wir(?:e|ing)|pins?|blocks?|code|sensors?|kit)\b", message, re.I):
            return False
        return bool(re.search(r"\bgrovator\b|\b(?:this|the) (?:platform|course|website|app|application)\b", message, re.I)
                    and re.search(r"\b(?:tell me about|what(?:'s| is)|who|explain|describe|about|introduce|what can i|how does|how do (?:i|we) use)\b", message, re.I))

    def is_phenomenon_question(self, message: str, e: Entities) -> bool:
        """"What is alcohol?", "what is soil?": a question about the substance or physical quantity a sensor measures, NOT about the sensor.
        Answered from general knowledge, never with the sensor's own description."""
        if e.strong or not GENERAL_CUE.search(message):
            return False
        if re.search(r"\b(?:sensors?|modules?|devices?|kits?|boards?|controllers?|gateway|connect\w*|wir(?:e|ing)|pins?|blocks?|this|these|it|its|here|page|lesson|project|application)\b", message, re.I):
            return False
        words = {w for w in norm(message).split() if len(w) >= 4}
        names = {w for s in self.k.sensors.values() for al in [s.name, *s.aliases] for w in norm(al).split() if len(w) >= 4} - self._NOT_PHENOMENON
        return bool(words & names)

    def is_general(self, message: str, e: Entities, hw_named: bool) -> bool:
        """A "what is X / how does X work" question about a technology: answered from model knowledge in student language."""
        if e.strong or not (GENERAL_CUE.search(message) and GENERAL_TOPIC.search(message)):
            return False
        # a comparison of two ideas ("difference between a sensor and an LED") is general knowledge even when a gateway device is named
        return not hw_named or bool(re.search(r"\bdifference between\b|\bversus\b|\bvs\.?\b", message, re.I))

    # ------------------------------------------------------------------ answers
    def answer(self, message: str, e: Entities, recent: Entities, hw_named: bool = False, page_only: bool = False) -> AppAnswer | None:
        """A deterministic answer, or None to fall through to retrieval / the model. A yes/no question gets its verdict FIRST ("**Yes.** ...")."""
        if not self.apps:   # the generic knowledge base: templates only for plain questions
            if self._qualified(message):
                return None   # "I only asked about X", "is it important to...", "why...", "without...": the model reads it
            if _YN_START.search(message):
                lead = self._yes_no_lead(message, e)   # a verdict only when the FILES decide it (need-a-block, is-there-a-block, interface, connect to this kit)
                if not lead:
                    return None   # "can I use X for Y?", "do I have to...": the model, never a "Yes" because X is documented
                sid = (self.detect(message).sensors or [None])[0]
                return AppAnswer("yes_no", lead, [f"{self.k.sensors[sid].name} > Sensor details"] if sid else ["Block sheet"])
            if not _PLAIN_LEAD.search(message) and not _ALL_BLOCKS.search(message) and not _COUNT_Q.search(message) and not re.search(r"\b(?:vcc|gnd|data|signal|trig|echo|sda|scl|tx|rx)\s+(?:pin|wire)\b", message, re.I) and not (self._sheet and _LOOKUP.search(message) and self.find_blocks(message, e)):
                return None   # a statement, not a how / what / which / show question (a block name plus "locate / find / where" is a lookup)
        r = self._answer_inner(message, e, recent, hw_named, page_only)
        if self.apps and (r is None or r.kind != "not_documented") and _YN_START.search(message) and not (r is not None and r.kind in ("safety_stop", "yes_no")):
            lead = self._yes_no_lead(message, e)
            if lead:   # a yes/no question gets the verdict and at most one supporting line: not the whole detail answer
                sid = (self.detect(message).sensors or [None])[0]
                src = r.sources if r is not None else ([f"{self.k.sensors[sid].name} > Sensor details"] if sid else ["Block sheet"])
                return AppAnswer("yes_no", lead, src)
        if r is not None and r.kind == "blocks" and _WIRING.search(message):   # "how do I connect X and which blocks do I need?": both parts were asked
            own = [self.k.sensors[x] for x in self.detect(message).sensors if x in self.k.sensors and self.k.sensors[x].kit_connections]
            if own:
                conn = self._guide_connect(own[0], self.detect(message).kits)[0]
                r.text = f"### How to connect the {own[0].name.split(' (')[0]}\n\n{conn}\n\n### Blocks\n\n{r.text}"
        return r

    def _answer_inner(self, message: str, e: Entities, recent: Entities, hw_named: bool = False, page_only: bool = False) -> AppAnswer | None:
        """The deterministic answer builders (see answer())."""
        if _SPEC_Q.search(message) and (e.sensors or e.kits or re.search(r"\b(?:sensor|kit|controller|module|board)\b", message, re.I)):
            return AppAnswer("not_documented", NOT_DOCUMENTED + " (The sensor and kit documents do not give weight, size or price.)", ["Sensor list"])
        palette = self._block_catalog_answer(message, e)
        if palette:
            return palette
        if not (hw_named and not page_only and not e.strong):  # a gateway device NAMED in the message (not just an open page) keeps the old flow
            cat = self._catalog_answer(message, e)
            if cat:
                return cat
        if not self.apps:  # generic knowledge base: sensors, kits and blocks only (applications can be added later as files)
            return self._generic_answer(message, e)
        if (e.sensors and all(self.k.sensors[x].kit_connections and x not in self._lesson_sensors() for x in e.sensors)
                and not e.applications and not e.blocks):
            return None  # about another sensor of the list (e.g. "what if the ultrasonic sensor is not working"): not the lesson, so retrieval answers
        ctx = e.merge(recent) if (e.strong or recent.strong) else e
        app_id = (ctx.applications or ctx.weak or [None])[0]
        if app_id is None and ctx.sensors:
            app_id = next((a.id for a in self.apps.values() if a.circuit.sensor in ctx.sensors), None)
        if app_id is None and not hw_named and self.default_app() and not (e.kits and not e.sensors):
            app_id = self.default_app()  # one application installed: "How do I connect the sensor?" is about it
        if app_id is None:
            return None
        a = self.apps[app_id]
        msg = message
        from_default = not (e.applications or e.sensors or e.blocks or e.kits or e.weak or recent.strong)  # nothing in the message points at the lesson
        if hw_named and not (e.applications or e.sensors or e.blocks):
            # a generic gateway word ("led") plus an application hint ("spo2", "LED 3 OFF"): only the exact FAQ / limits are safe to answer
            return (self._faq(a, msg) if e.weak else None) or (self._thresholds(a) if (e.weak and _THRESH.search(msg)) else None)

        if "govator_controller_pi" in e.kits and re.search(r"\bled\b|led board", msg, re.I) and _WIRING.search(msg):
            return self._controller_gap(a)  # the lesson's LED board on the controller is not documented

        if _LINE_BY_LINE.search(msg):
            return self._line_by_line(a)
        if _BUILD.search(msg) and not _CODE.search(msg):
            return self._build_guide(a)
        if _MEASURE.search(msg):
            how = self.k.sensors[a.circuit.sensor].how_it_measures
            if how:
                return AppAnswer("how_it_measures", "How the block code measures:\n" + "\n".join(f"- {h}" for h in how), [f"sensors/{a.circuit.sensor}/measure"])
        stmt = self._statement(a, msg)
        if stmt:
            return stmt
        fact = self._sensor_fact(a, e, msg)
        if fact:
            return fact
        block = self._block_named(e)
        if block and _BLOCK_Q.search(msg) and not _CODE.search(msg):
            return self._block_detail(block)
        if _CODE.search(msg) and not _BLOCKS.search(msg):
            return self._code(a, e, msg, recent)
        if _BLOCKS.search(msg):
            return self._block_stack(a)
        led = _LED_Q.search(msg)
        if led and (_WIRING.search(msg) or re.search(r"\b(?:gpio|pin|port)\b", msg, re.I)):
            return self._led_pin(a, int(led.group(1)))
        if _WIRING.search(msg) and not _STEPS.search(msg) and (not from_default or _GENERIC_REF.search(msg)):
            return self._wiring(a, e)  # ("how do I connect the MPU6050" must not be answered with the lesson's wiring)
        if _STEPS.search(msg):
            return self._steps(a)
        if _EXTRA.search(msg):
            return self._extra(a)
        faq = self._faq(a, msg)
        if faq:
            return faq
        if _THRESH.search(msg) and (ctx.any or e.any):
            return self._thresholds(a)
        if _WHAT_DOES.search(msg) and _DEF_CUE.search(msg):
            return self._what_is(a)
        return None

    # ---- builders -------------------------------------------------------------------------------
    def _img(self, media_id: str) -> list[dict]:
        m = self.k.media.get(media_id)
        return [{"url": _MEDIA_URL + m.file, "caption": m.caption, "verified": m.verified}] if m else []

    def _wiring(self, a, e: Entities) -> AppAnswer:
        base = f"applications/{a.id}"
        if "pulseoximeter_v2_uart" in e.sensors and "pulseoximeter_max30102" not in e.sensors:
            s = self.k.sensors["pulseoximeter_v2_uart"]
            rows = [{"sensor_pin": p.pin, "kit_pin": p.connects_to, "note": "", "verified": False} for p in s.pins]
            text = ("The V2.0 pulse oximeter is a different version from the one in the lesson: it talks over UART, not I2C. "
                    "The document gives these connections: 3V3 to 3.3V, GND to GND, RX to TXD, TX to RXD (TX and RX are crossed). "
                    "Which terminals on the kit carry TXD and RXD is not documented yet, and the table is not confirmed, so please check with your teacher.")
            return AppAnswer("wiring", text, [f"sensors/{s.id}"], {"title": f"{s.name}: connections", "columns": ["Sensor pin", "Connects to", "Note"],
                             "rows": rows, "note": "Not confirmed: see GAPS.md"}, grounded=True)
        sensor = self.k.sensors[a.circuit.sensor]
        kit = self.k.kits[a.circuit.kit]
        rows = [{"sensor_pin": c.sensor_pin, "kit_pin": c.kit_pin, "note": c.note, "verified": c.verified} for c in a.circuit.connections]
        pins = ", ".join(f"{c.sensor_pin} to {c.kit_pin}" for c in a.circuit.connections)
        leds = ", ".join(f"{l.name} = GPIO{l.gpio}" for l in a.circuit.leds)
        text = (f"The {sensor.name.split(' (')[0]} connects to the {kit.name.split(' (')[0]} with 4 wires (it uses {sensor.interface}): {pins}. "
                f"The program sets the LEDs on {leds}. Which terminals of the LED board each wire uses is not readable in the lesson's "
                f"diagram, so I don't have that detail yet: ask your teacher. "
                f"This is the wiring for the ESP32 kit in the lesson. If you are using the Grovator controller instead, tell me: that connection is not documented yet.")
        return AppAnswer("wiring", text, [f"{base}/circuit"], {"title": "Pulse oximeter to ESP32 kit", "columns": ["Sensor pin", "Kit pin", "Note"],
                         "rows": rows, "note": "From the lesson's circuit diagram"}, images=self._img(a.circuit.image))

    def _build_guide(self, a) -> AppAnswer:
        """Required parts + connections + numbered instructions, assembled from the application file."""
        k = self.k
        parts = [(k.sensors.get(c) or k.kits.get(c)).name if not c.startswith("other:") else c[6:] for c in a.components]
        steps = a.build_steps or [f"{s.title}: {s.text}" for s in a.steps]
        text = ("To create this application you need:\n" + "\n".join(f"- {p}" for p in parts)
                + "\n\nConnections (ESP32 kit): see the table below.\n\nStep by step:\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1)))
        rows = [{"sensor_pin": c.sensor_pin, "kit_pin": c.kit_pin, "note": c.note, "verified": c.verified} for c in a.circuit.connections]
        bl = [k.blocks[b] for b in a.block_stack]
        return AppAnswer("build_guide", text, [f"applications/{a.id}/steps", f"applications/{a.id}/circuit", *[f"blocks/{b.id}" for b in bl]],
                         {"title": "Pulse oximeter to ESP32 kit", "columns": ["Sensor pin", "Kit pin", "Note"], "rows": rows, "note": "From the lesson's circuit diagram"},
                         blocks=[{"order": i, "title": b.title, "description": b.description} for i, b in enumerate(bl, 1)],
                         images=self._img(a.circuit.image))

    # ---- sensor catalog (sensor list + gateway dataset) -------------------------------------------------
    def _kit_short(self, kit_id: str) -> str:
        return self.k.kits[kit_id].name.split(" (")[0]

    @staticmethod
    def _cat(s) -> str:
        return s.category.lower() if s.category not in ("", "-") else "sensor"

    def _lesson_sensors(self) -> set[str]:
        return {a.circuit.sensor for a in self.apps.values()}

    def _catalog_answer(self, message: str, e: Entities) -> AppAnswer | None:
        msg = message
        if _LED_Q.search(msg):
            return None  # "LED 1 / led_2" are the lesson's LEDs
        sensors = [x for x in e.sensors if self.k.sensors[x].kit_connections]
        if sensors == ["relay_module"] and _PINRULE_Q.search(msg):
            return self._pin_rules(msg, e.kits)  # "which pins are the relay pins" is about the kit, not the relay module
        if sensors:
            sid = sensors[0]
            s = self.k.sensors[sid]
            pr = self.pin_role(msg, s)
            if pr:
                return pr
            esp_only = e.kits == ["esp32_kit"]
            if sid in self._lesson_sensors() and (not e.kits or esp_only):
                return None  # the lesson's own wiring (verified diagram) is answered by the application
            if _VOLT_Q.search(msg) and not _TROUBLE.search(msg) and not self._uncovered(msg, _VOLT_WORDS):
                return self._sensor_voltage(s, e.kits)
            wiring = _WIRING.search(msg)
            if wiring and not _STEPS.search(msg) and not _CODE.search(msg) and not self._uncovered(msg, _CONNECT_WORDS | _ABOUT_WORDS | _PROGRAM_WORDS):
                return self._sensor_guide(s, e.kits, what=bool(re.search(r"\bexplain\b|\bdescribe\b|\btell me about\b|\bwhat (?:is|are)\b|\bhow (?:does|do)\b[^?.!]{0,40}\bwork", msg, re.I)),
                                          connect=True, program=bool(re.search(r"\bblocks?\b|\bprogram\b|\bcode\b|\bsteps?\b|\bbuild\b|\bcreate\b|\bmake\b|\bproject\b|\bapplication\b", msg, re.I)))
            fact = self._sensor_fact(None, e, msg)
            if fact:
                return fact
            if _EXAMPLE.search(msg) or (_CODE.search(msg) and s.example_code and sid not in self._lesson_sensors() and not s.blocks):
                return self._sensor_example(s)
            if _ABOUT.search(msg) and not _TROUBLE.search(msg) and not _CALC_Q.search(msg) and not _HOW_WORKS.search(msg) and not self._uncovered(msg, _ABOUT_WORDS):   # "what is it USED FOR" is for the model   # formula / calculation questions go to the explain mode
                return self._sensor_about(s, e.kits)
            return None
        if _PINRULE_Q.search(msg):
            return self._pin_rules(msg, e.kits)
        if _COUNT_Q.search(msg) and not (e.sensors or e.blocks or e.applications) and not _BUILD.search(msg):
            return self._sensor_count(msg)
        if _LIST_Q.search(msg) and not (e.sensors or e.blocks or e.applications) and not _BUILD.search(msg) and not self.purpose_list_q(msg):   # a kit named alone ("what sensors are in the kit") is still the catalog
            return self._sensor_list(msg)
        return None

    def purpose_list_q(self, msg: str) -> bool:
        """"which sensors can I use for a smart parking system": parts for a purpose (model picks from the parts list), not the catalog of the kit."""
        return bool(_LIST_Q.search(msg) and _PURPOSE.search(msg) and not _CATALOG_AXIS.search(msg))

    def _voltage_verdict(self, s, asked: str) -> str | None:
        """"Can I power it with 3.3V?": Yes / No from the sensor's VCC rows (per kit); None when the data does not say."""
        want = float(asked)
        yes, no, unclear = [], [], []
        for kc in s.kit_connections:
            pin = next((p for p in kc.pins if re.fullmatch(r"(?i)vcc|vin|v\+|vdd|power", p.pin.strip())), None)
            if not pin:
                continue
            kit = self._kit_short(kc.kit)
            volts = {float(v) for v in re.findall(r"(\d+(?:\.\d+)?)\s?V\b", pin.connects_to, re.I)} | ({3.3} if re.search(r"3v3", pin.connects_to, re.I) else set())
            if not volts or re.search(r"verify|not documented", pin.connects_to, re.I):
                unclear.append(f"On the {kit} the module's voltage is not documented: check the label on the module first.")
            elif want in volts:
                yes.append(f"On the {kit} the VCC pin connects to **{pin.connects_to}**.")
            else:
                no.append(f"On the {kit} the VCC pin connects to **{pin.connects_to}**, not {asked}V.")
        name = s.name.split(" (")[0]
        if yes:
            return f"**Yes.** The {name} can be powered with {asked}V. " + " ".join([*yes, *no, *unclear])
        if no and not unclear:
            return "**No.** " + " ".join(no) + " Ask your teacher before using another voltage."
        return None

    # ---- "what does the DATA pin do", "where does the VCC wire go": a short answer about ONE pin ------------------------------
    _PIN_GROUPS = {
        "power": ({"vcc", "vin", "5v", "3v3", "v+", "vdd"}, "the **power** pin: the sensor takes the energy it needs to run from here"),
        "ground": ({"gnd", "ground"}, "the **ground** pin (0V): the return path for the current, always connected to the controller's GND"),
        "signal": ({"data", "signal", "do", "d0", "out", "dt"}, "the **signal** pin: it sends the sensor's reading (HIGH or LOW) to the controller"),
        "analog": ({"ao", "a0"}, "the **analog output**: it sends a changing value (a number), not only HIGH or LOW"),
        "trig": ({"trig", "trigger"}, "the **trigger** pin: the controller sends a short pulse here to start one distance measurement"),
        "echo": ({"echo"}, "the **echo** pin: the sensor sends back a pulse here; how long it lasts tells the distance"),
        "sda": ({"sda"}, "the I2C **data** line: sensor and controller exchange data on it"),
        "scl": ({"scl"}, "the I2C **clock** line: it keeps sensor and controller in step"),
        "tx": ({"tx"}, "the UART **transmit** pin: it sends data out (it goes to the other side's RX)"),
        "rx": ({"rx"}, "the UART **receive** pin: it takes data in (it comes from the other side's TX)"),
        "sck": ({"sck"}, "the **clock** pin of the weight sensor's data link"),
    }

    def pin_role(self, msg: str, s) -> AppAnswer | None:
        """One pin of the sensor in focus: what it is for and where it goes in each kit (0 tokens)."""
        word = re.search(r"\b(vcc|vin|gnd|ground|data|signal|trig|trigger|echo|sda|scl|tx|rx|dt|sck|d0|ao|a0)\b", msg, re.I)
        asks = re.search(r"\bwhat (?:does|do|is|are)\b|\bwhere (?:does|do|should|will|to)\b|\b(?:and|what about|how about)\s+(?:the\s+)?\w+\s+(?:pin|wire)\b", msg, re.I)
        if not word or not asks or re.search(r"\bwhich pin\b|\bhow (?:do|to|can)\b|\bsteps?\b|\bwhy\b", msg, re.I):
            return None
        w = word.group(1).lower()
        group = next(((k, v) for k, v in self._PIN_GROUPS.items() if w in v[0]), None)
        if not group:
            return None
        aliases, role = group[1]
        lines = []
        for kc in s.kit_connections:
            pin = next((p for p in kc.pins if p.pin.strip().lower() in aliases), None)
            if pin:
                lines.append(f"- **{self._kit_short(kc.kit)}**: {pin.pin} \u2192 {self._plain_target(pin.connects_to)}")
        name = s.name.split(" (")[0]
        text = f"**{word.group(1).upper()}** is {role}."
        if lines:
            text += f"\n\nOn the {name}:\n" + "\n".join(lines)
        text += f"\n\nSay \"how do I connect the {name.lower()}\" for the full connection steps."
        return AppAnswer("pin_role", text, [f"{s.name} > Sensor details"])

    def _digital_hint(self, s, kit_id: str) -> str:
        rule = next((r for r in self.k.kits[kit_id].pin_rules if r.name == {"digital": "digital", "analog": "analog"}.get(s.interface, "")), None)
        return f" ({rule.name} pins: {', '.join(rule.pins)})" if rule and rule.name in ("digital", "analog") else ""

    # ---- structured sensor guide: what it is, how to connect, how it fits the block program ------------------------------
    def _guide_connect(self, s, kit_ids: list[str]) -> tuple[str, list[str]]:
        """"How to connect" section: one block per kit with a bullet per pin. Returns (markdown, source names)."""
        shown = [kc for kc in s.kit_connections if not kit_ids or kc.kit in kit_ids]
        parts = []
        for kc in shown:
            head = f"**{self._kit_short(kc.kit)}**" + (f" ({kc.interface})" if kc.interface and kc.interface.lower() not in ("none", "-") else "")
            steps = self._connector_steps(s, kc)
            if steps:
                parts.append(head + "\n" + steps)
                continue
            pins = "\n".join(f"- **{p.pin}** \u2192 {self._plain_target(p.connects_to)}" + (f" ({p.note})" if p.note else "") for p in kc.pins) or "- no pins are given"
            extra = []
            hint = self._digital_hint(s, kc.kit)
            if hint:
                extra.append(f"Usable {hint.strip()[1:-1]}")
            if kc.note:
                extra.append(f"Note: {kc.note.rstrip('.')}.")
            if kc.warning:
                extra.append(f"Warning: {self._plain_warning(kc.warning)}")
            parts.append(head + "\n" + pins + ("\n\n" + "\n\n".join(extra) if extra else ""))
        missing = [x for x in ("esp32_kit", "govator_controller_pi") if x not in {kc.kit for kc in shown} and (not kit_ids or x in kit_ids)]
        if missing:
            parts.append("**Not documented:** " + ", ".join(self._kit_short(x) for x in missing) + " (this sensor's connection for that kit is not in my files).")
        if not kit_ids and len(shown) > 1:
            parts.append("Tell me which kit you use if you want only one.")
        return "\n\n".join(parts), [f"{s.name} > Sensor details"]

    @staticmethod
    def _plain_target(t: str) -> str:
        """The dataset's "Available digital GPIO" is a category, not a place: say where the wire goes."""
        return "a free digital GPIO connector (its Signal pin)" if t.strip().lower() == "available digital gpio" else t

    @staticmethod
    def _plain_warning(w: str) -> str:
        return w.replace(_SHIFT_RULE, _SHIFT_PLAIN)

    def _connector_steps(self, s, kc) -> str:
        """A row that says only "<signal> -> Available digital GPIO" (the gateway dataset): numbered steps a student can follow, from the
        row's note (what the connector provides) and the kit's pin list. Nothing is added that the record does not say."""
        if not kc.pins or not all(p.connects_to.lower().startswith("available ") for p in kc.pins):
            return ""
        note = kc.note or ""
        rule = next((r for r in self.k.kits[kc.kit].pin_rules if r.name == "digital"), None) if kc.kit in self.k.kits else None
        where = "a free digital GPIO connector" + (f" ({', '.join(rule.pins)})" if rule else "")
        m = re.search(r"provides ([^.]+?)\.", note)
        conn = [x.strip() for x in re.split(r",|\band\b", m.group(1)) if x.strip()] if m else []
        steps = [f"Plug the sensor into {where}."]
        steps += [f"**{p.pin}** \u2192 the connector's **Signal** pin." for p in kc.pins]
        power = [x for x in conn if x.lower() != "signal"]
        if power:
            line = "Power: the connector's " + " and ".join(f"**{x}**" for x in power) + "."
            if re.search(r"not documented|verify the module voltage", note, re.I):
                v = next((x for x in power if re.match(r"\d", x)), "")
                line += (" The module's working voltage is not documented, so check the voltage printed on the module first"
                         + (f"; if it is not a {v} module, ask your teacher before switching on." if v else "."))
            steps.append(line)
        out = "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1))
        extra = [x for x in re.split(r"(?<=\.)\s+", note) if x and not re.search(r"provides|not documented|verify the module voltage", x, re.I)]
        if extra:
            out += "\n\nNote: " + " ".join(extra)
        if kc.warning:
            out += "\n\nWarning: " + self._plain_warning(kc.warning)
        return out

    def _sensor_voltage(self, s, kit_ids: list[str]) -> AppAnswer:
        """"What voltage does X need": the power rows of each kit's record, labelled by kit. A voltage that is not documented is said so."""
        name = s.name.split(" (")[0]
        shown = [kc for kc in s.kit_connections if not kit_ids or kc.kit in kit_ids]
        src = [f"{s.name} > Sensor details"]
        if not shown:
            return AppAnswer("not_documented", f"I don't have that detail yet: the {name}'s voltage is not in my files for that kit. Check the label on the module or ask your teacher.", src, grounded=True)
        out = [f"## {name}: voltage"]
        for kc in shown:
            kit = f"**{self._kit_short(kc.kit)}:** "
            pwr = [p for p in kc.pins if re.match(r"(?i)^(?:vcc|vin|v\+|vdd|power|\+?\d+(?:\.\d+)?v)$", p.pin)]
            gnd = [p for p in kc.pins if re.match(r"(?i)^gnd$", p.pin)]
            note = kc.note or ""
            if pwr:
                txt = ", ".join(f"{p.pin} \u2192 {p.connects_to}" for p in pwr + gnd) + "."
            elif re.search(r"not documented|verify the module voltage", note, re.I):
                m = re.search(r"provides ([^.]+?)\.", note)
                conn = [x.strip() for x in re.split(r",|\band\b", m.group(1)) if x.strip() and x.strip().lower() != "signal"] if m else []
                txt = ("the module's working voltage is not documented. " + (f"The connector gives {' and '.join(conn)}. " if conn else "")
                       + "Check the voltage printed on the module before you connect it.")
            else:
                txt = "not documented in my files."
            if kc.warning:
                txt += " " + self._plain_warning(kc.warning)
            out.append(kit + txt)
        if not kit_ids and len(shown) > 1:
            out.append("Tell me which kit you use if you want only one.")
        return AppAnswer("sensor_voltage", "\n\n".join(out), src, grounded=True)

    def _guide_program(self, s) -> str:
        """"Typical program" section from the block sheet: Start, Use [sensor], the sensor's own blocks in order, then use the reading."""
        bl = [b for b in self._sheet if b.sensor == s.id]
        if not bl:
            return ""
        use = next((b for b in self._sheet if b.title.startswith("Use [")), None)
        steps = []   # the Start block is only a reader's marker: the program works without it, so it is not a step
        if use:
            steps.append(f"**Use [sensor]** (Common Actions): {use.description} Pick the {s.name.split(' (')[0]} in the dropdown if it is listed.")
        steps += [f"**{b.title}**: {b.description}" for b in bl]
        steps.append("Use the reading: keep it in a variable (Variables \u203a Set \u2026 to) and show it with a Print block (Text \u203a Print), or send it to the mobile app with a Print text to mobile block (Mobile).")
        return "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1))


    def _sensor_guide(self, s, kit_ids: list[str], what: bool = False, connect: bool = True, program: bool = False) -> AppAnswer:
        """Only the parts the student asked for: what it is, how to connect it, the block program. Nothing else."""
        name = s.name
        if connect and kit_ids and not [kc for kc in s.kit_connections if kc.kit in kit_ids]:
            return AppAnswer("not_documented", f"I don't have that detail yet: the {name} has no documented connection for "
                             + " or ".join(self._kit_short(x) for x in kit_ids) + ". Please ask your teacher.", [f"{name} > Sensor details"], grounded=True)
        src = [f"{name} > Sensor details"]
        out = [f"## {name}", f"{self._cat(s).capitalize()}" + (f" \u00b7 {s.interface} interface" if s.interface not in ("none", "") else "")]
        if what:
            out += ["### What it is", s.working or s.description]
        if connect and s.kit_connections:
            out += ["### How to connect", self._guide_connect(s, kit_ids)[0]]
        prog = self._guide_program(s) if program else ""
        if prog:
            out += ["### Typical program in the ESP32 block editor", prog]
            src.append(f"Blocks: Sensors-ESP32 > {next(b.sub_category for b in self._sheet if b.sensor == s.id)}")
        return AppAnswer("sensor_about" if what and not connect else "sensor_connect", "\n\n".join(out), src)


    def _sensor_about(self, s, kit_ids: list[str]) -> AppAnswer:
        return self._sensor_guide(s, kit_ids, what=True, connect=False)

    def _sensor_example(self, s) -> AppAnswer:
        files = [(self._kit_short(kc.kit), kc.example_code) for kc in s.kit_connections if kc.example_code] or ([("sensor list", s.example_code)] if s.example_code else [])
        text = (f"**Example programs for the {s.name}**\n\n" + "\n".join(f"- {k}: {f}" for k, f in files)
                + "\n\nI don't have their code, so I can't show it." if files else f"The sensor lists give no example program for the {s.name}. I don't have that detail yet.")
        return AppAnswer("sensor_example", text, [f"{s.name} > Sensor details"])

    def _pin_rules(self, msg: str, kit_ids: list[str]) -> AppAnswer:
        wanted = [w for w in ("digital", "analog", "i2c", "uart", "relay", "keypad", "motor", "stepper") if re.search(rf"\b{w}\b", msg, re.I)]
        if re.search(r"\b(?:sda|scl)\b", msg, re.I) and "i2c" not in wanted:
            wanted.append("i2c")
        if re.search(r"\b(?:rx|tx)\b", msg, re.I) and "uart" not in wanted:
            wanted.append("uart")
        kits = [self.k.kits[x] for x in (kit_ids or list(self.k.kits)) if x in self.k.kits and self.k.kits[x].pin_rules]
        lines, src = [], []
        for kit in kits:
            rules = [r for r in kit.pin_rules if not wanted or any(w in r.name for w in wanted)]
            block = [f"### {self._kit_short(kit.id)}"]
            if re.search(r"\bwiring rules\b", msg, re.I) and kit.wiring_rules:
                block.append("**Wiring rules**\n" + "\n".join(f"{n}. {r}" for n, r in enumerate(kit.wiring_rules, 1)))
            if rules:
                block.append("\n".join(f"- **{r.name}**: {', '.join(r.pins)}" + (f" ({r.note})" if r.note else "") for r in rules))
            if len(block) > 1:
                lines.append("\n\n".join(block))
            src.append(f"Kit: {kit.name}")
        if not lines:
            return AppAnswer("not_documented", NOT_DOCUMENTED, src or ["kits"])
        return AppAnswer("pin_rules", "\n\n".join(lines) + ("\n\nTell me which kit you use if you want only one." if len(kits) > 1 and not kit_ids else ""), src)

    def _sensor_count(self, msg: str) -> AppAnswer:
        """How many sensors / modules the kit documents, and how they split (0 tokens). A word like "I2C" or "actuators" narrows the count."""
        iface_words = {"i2c": "I2C", "uart": "UART", "analog": "analog", "digital": "digital", "usb": "USB", "relay": "relay"}
        want_if = [v for w, v in iface_words.items() if re.search(rf"\b{w}\b", msg, re.I)]
        outs_only = bool(re.search(r"\bactuators?\b|\boutputs?\b", msg, re.I))
        items = [x for x in self.k.sensors.values() if x.kit_connections or x.working]
        if want_if:
            items = [x for x in items if x.interface in want_if]
        if outs_only:
            items = [x for x in items if x.category == "Output" or not x.category]
        what = ("I2C " if want_if == ["I2C"] else "") + ("actuators and output modules" if outs_only else "sensors and modules")
        if want_if and want_if != ["I2C"]:
            what = f"{' / '.join(want_if)} {what}"
        lines = []
        for cat in ("Input", "Output"):
            sub = [x for x in items if x.category == cat]
            if sub:
                by = {}
                for x in sub:
                    by[x.interface] = by.get(x.interface, 0) + 1
                lines.append(f"- **{cat}**: {len(sub)} ({', '.join(f'{k} {v}' for k, v in sorted(by.items()))})")
        other = [x for x in items if x.category not in ("Input", "Output")]
        if other:
            lines.append(f"- **Other**: {len(other)}")
        return AppAnswer("sensor_count", f"There are **{len(items)}** {what} documented for the kit:\n\n" + "\n".join(lines)
                         + "\n\nSay \"list all the sensors\" and I'll name each one.", ["Sensor list"])

    def _sensor_list(self, msg: str) -> AppAnswer:
        iface_words = {"i2c": "I2C", "uart": "UART", "analog": "analog", "digital": "digital", "usb": "USB", "relay": "relay"}
        want_if = [v for w, v in iface_words.items() if re.search(rf"\b{w}\b", msg, re.I)]
        want_cat = "Output" if re.search(r"\bactuators?|\boutputs?\b", msg, re.I) else ("Input" if re.search(r"\binput (?:sensors|devices)\b|\binputs\b", msg, re.I) else "")
        items = [s for s in self.k.sensors.values() if s.kit_connections or s.working]
        if want_if:
            items = [s for s in items if s.interface in want_if]
        if want_cat:
            items = [s for s in items if s.category == want_cat or not s.category]
        groups: dict[str, list[str]] = {}
        for s in items:
            groups.setdefault(f"{s.category if s.category not in ('', '-') else 'Other'} - {s.interface}", []).append(s.name)
        text = f"**{len(items)} documented**\n\n" + "\n\n".join(f"**{g}**\n{', '.join(sorted(n))}" for g, n in sorted(groups.items()))
        return AppAnswer("sensor_list", text + "\n\nAsk me how any of them works or connects.", ["Sensor list"])

    # ---- generic mode (no application installed) -------------------------------------------------------
    def _generic_answer(self, message: str, e: Entities) -> AppAnswer | None:
        msg = message
        sensors = [x for x in e.sensors]
        s = self.k.sensors[sensors[0]] if sensors else None
        if _MEASURE.search(msg):
            having = [self.k.sensors[x] for x in sensors if self.k.sensors[x].how_it_measures] or [x for x in self.k.sensors.values() if x.how_it_measures]
            if len(having) == 1:
                h = having[0]
                return AppAnswer("how_it_measures", f"How the block code of the {h.name.split(' (')[0]} measures:\n" + "\n".join(f"- {t}" for t in h.how_it_measures), [f"{h.name} > How the block code measures"])
        if s:
            fact = self._sensor_fact(None, e, msg)
            if fact:
                return fact
        if e.blocks:
            b = self.k.blocks[e.blocks[0]]
            if _CODE.search(msg):
                return self._block_code_answer([b])
            if _BLOCK_Q.search(msg):
                return self._block_detail(b)
        carried = self._carried_sensors(msg, e)
        s = self.k.sensors[carried[0]] if carried else None   # a stale sensor must not answer a block question about something else
        if _BLOCKS.search(msg) or _CODE.search(msg) or (s and s.blocks and re.search(r"\bblocks?\b", msg, re.I)):
            if s and s.blocks:
                bl = [self.k.blocks[b] for b in s.blocks]
                if _CODE.search(msg) and not _BLOCKS.search(msg):
                    return self._block_code_answer(bl)
                chain = " -> ".join(f"[{b.title}]" for b in bl)
                text = (f"For the {s.name.split(' (')[0]} the documented blocks are, stacked top to bottom: {chain}. "
                        "Ask me to show the code of any block or what it does.")
                return AppAnswer("blocks", text, [f"Block: {b.title}" for b in bl],
                                 blocks=[{"order": i, "title": b.title, "description": b.description} for i, b in enumerate(bl, 1)])
        return None

    def _block_code_answer(self, bl) -> AppAnswer:
        if not any(b.code for b in bl):
            sid = next((b.sensor for b in bl if b.sensor), None)
            bl = [b for b in self.k.blocks.values() if sid and b.sensor == sid and b.code] or bl
        bl = [b for b in bl if b.code]
        if not bl:
            return AppAnswer("not_documented", "**No code available.**\n\nThe block sheet lists which blocks exist, where they are and what they do, but it gives no code for them. "
                             + NOT_DOCUMENTED + "\n\nI can show you ‘where the block is’ or ‘what it does’ instead.", ["Block sheet"])
        code = [{"title": b.title, "language": b.language, "code": b.code.rstrip(), "note": " ".join(b.code_notes)} for b in bl]
        return AppAnswer("code", "Here is the code behind " + ("this block." if len(bl) == 1 else "these blocks, in the order you stack them."),
                         [f"Block: {b.title}" for b in bl], code=code)

    def _statement(self, a, msg: str) -> AppAnswer | None:
        """"What does led_1.on() do?": find the line-by-line part of the lesson program that contains that statement."""
        toks = [re.sub(r"\s+", "", t.lower()) for t in _CODE_TOKEN.findall(msg.replace("`", ""))]
        toks = [t for t in toks if len(t) >= 6]
        if not toks:
            return None
        hits = [(i, ex) for i, ex in enumerate(a.program.explanations, 1) for tok in toks
                if any(tok in re.sub(r"\s+", "", frag.lower()) for frag in ex.code.split(" / "))]
        if not hits:
            return None
        i, ex = hits[0]
        extra = f" (This statement appears in {len(hits)} places in the program; this is the first.)" if len(hits) > 1 else ""
        text = f"That is part of this section of the lesson program:\n{ex.code.replace(' / ', chr(10))}\n\nWhat it does: " + " ".join(ex.meaning) + extra
        return AppAnswer("statement", text, [f"applications/{a.id}/line-by-line-{i}"])

    def _uncovered(self, msg: str, allowed: set[str]) -> list[str]:
        return uncovered_words(msg, allowed, self._strong)

    def _sensor_fact(self, a, e: Entities, msg: str) -> AppAnswer | None:
        """Plain facts of the sensor file (I2C address, frequency, UART baud rate, variable names): read from it, not searched for."""
        sid = e.sensors[0] if e.sensors else (a.circuit.sensor if (a and (e.any or not e.kits)) else None)
        s = self.k.sensors.get(sid or "")
        if not s or not _FACT_Q.search(msg) or not (e.sensors or re.search(r"\b(?:sensor|oximeter|max30102|i2c|uart)\b", msg, re.I)):
            return None
        m, src = msg.lower(), [f"sensors/{s.id}"]
        if s.i2c and re.search(r"address", m):
            return AppAnswer("fact", f"The {s.name.split(' (')[0]} uses I2C address {s.i2c.address} (SCL {s.i2c.scl}, SDA {s.i2c.sda}).", src)
        if s.i2c and re.search(r"frequency", m) and s.i2c.freq:
            return AppAnswer("fact", f"The I2C frequency in the block code is {s.i2c.freq} Hz.", src)
        if s.uart and re.search(r"baud", m):
            return AppAnswer("fact", f"The {s.name} uses UART {s.uart.uart_id} at {s.uart.baudrate} baud (TX GPIO{s.uart.tx_gpio}, RX GPIO{s.uart.rx_gpio} in the code).", src)
        if re.search(r"variable", m):
            return AppAnswer("fact", f"The variable names for the {s.name.split(' (')[0]} are: " + ", ".join(s.variables) + ".", src)
        if re.search(r"interface|i2c|uart", m):
            return AppAnswer("fact", f"The {s.name.split(' (')[0]} uses {s.interface}." + (" Not UART/RX/TX: the lesson's circuit uses SDA and SCL." if s.interface == "I2C" else ""), src)
        return None

    def _led_pin(self, a, n: int) -> AppAnswer | None:
        led = next((l for l in a.circuit.leds if l.name == f"led_{n}"), None)
        if led is None:
            return None
        text = (f"In the lesson program LED {n} ({led.name}) is set up as an output on GPIO{led.gpio}. It means: {led.meaning}. Which terminal of the LED board "
                f"its wire uses is not readable in the lesson's diagram, so I don't have that detail yet: ask your teacher.")
        return AppAnswer("led_pin", text, [f"applications/{a.id}/circuit"], images=self._img(a.circuit.image))

    def _controller_gap(self, a) -> AppAnswer:
        text = ("I don't have that detail yet. The documents I have don't say how the pulse oximeter connects to the Grovator controller. "
                "Its GPIO numbers are different from the ESP32 kit in the lesson (for example GPIO22 is Relay 2 on the controller, but it is the I2C clock, SCL, on the ESP32 kit), "
                "so I can't copy the lesson's wiring across. Please ask your teacher.")
        return AppAnswer("not_documented", text, ["kits/govator_controller_pi"], grounded=True)

    def _block_stack(self, a) -> AppAnswer:
        bl = [self.k.blocks[b] for b in a.block_stack]
        chain = " -> ".join(f"[{b.title}]" for b in bl)
        text = (f"You need 3 blocks, stacked top to bottom: {chain}. 'Use' sets up the sensor, 'Read' loads the sensor functions, and 'Store' puts the heart rate and "
                f"SpO2 into two variables you can use. Ask me to show the code of any block. The lesson's own program also uses blocks for the LED board, "
                f"time, print and if/else; I don't have their block definitions yet.")
        return AppAnswer("blocks", text, [f"blocks/{b.id}" for b in bl],
                         blocks=[{"order": i, "title": b.title, "description": b.description} for i, b in enumerate(bl, 1)], images=self._img("deck_page_11"))

    def _block_named(self, e: Entities):
        return self.k.blocks[e.blocks[0]] if e.blocks else None

    def _block_detail(self, b) -> AppAnswer:
        text = f"{b.title}: {b.description}"
        return AppAnswer("block", text, [f"blocks/{b.id}"], blocks=[{"order": 1, "title": b.title, "description": b.description}])

    def _code(self, a, e: Entities, msg: str, recent: Entities | None = None) -> AppAnswer:
        asks_program = re.search(r"\b(?:lesson|program|full|whole|complete|micropython)\b", msg, re.I)
        wants_block = bool(e.blocks) or re.search(r"\bblocks?\b", msg, re.I) or bool(recent and recent.blocks and not asks_program)
        if wants_block:
            bl = [self.k.blocks[i] for i in (e.blocks or a.block_stack)]
            code = [{"title": b.title, "language": b.language, "code": b.code.rstrip(), "note": " ".join(b.code_notes)} for b in bl]
            text = "Here is the code behind " + ("this block." if len(bl) == 1 else "the 3 blocks, in the order you stack them.")
            return AppAnswer("code", text, [f"blocks/{b.id}" for b in bl], code=code)
        text = ("Here is the lesson's program (MicroPython). It reads the heart rate and SpO2 forever, prints them, and lights LED 1, 2 or 3 by heart rate. "
                "Ask me to explain it line by line.")
        return AppAnswer("code", text, [f"applications/{a.id}/program"],
                         code=[{"title": a.title + ": program", "language": "python", "code": a.program.code.rstrip(), "note": " ".join(a.program.code_notes)}])

    def _line_by_line(self, a) -> AppAnswer:
        parts = [f"{i}. {e.code}\n   " + " ".join(e.meaning) for i, e in enumerate(a.program.explanations, 1)]
        text = "Here is what the lesson's program does, part by part:\n\n" + "\n\n".join(parts)
        return AppAnswer("explain_code", text, [f"applications/{a.id}/line-by-line-{i}" for i in range(1, len(a.program.explanations) + 1)])

    def _steps(self, a) -> AppAnswer:
        text = "The lesson uses a 5 step process:\n" + "\n".join(f"{s.n}. {s.title}: {s.text}" for s in a.steps)
        return AppAnswer("steps", text, [f"applications/{a.id}/steps"], images=self._img("deck_page_6"))

    def _thresholds(self, a) -> AppAnswer:
        rows = [{"sensor_pin": t.name, "kit_pin": t.rule, "note": t.result, "verified": True} for t in a.thresholds]
        text = ("These are the limits used in the lesson's program. SpO2: 95 or more prints 'Normal oxygen level', below 95 prints 'Low oxygen level'. "
                "Heart rate: 90 BPM or more lights LED 1, 80 to 89 lights LED 2, below 80 lights LED 3 (the LEDs follow the heart rate, not the oxygen level). "
                "A reading of 0 means no finger or no valid reading. These are classroom limits, not medical advice.")
        return AppAnswer("thresholds", text, [f"applications/{a.id}/logic"], {"title": "Limits in the lesson program", "columns": ["Case", "Rule", "What happens"],
                         "rows": rows, "note": "Classroom limits, not medical advice"})

    def _extra(self, a) -> AppAnswer:
        text = "Resources:\n" + "\n".join(f"- {r}" for r in a.resources) + "\n\nThink about it:\n" + "\n".join(f"- {q}" for q in a.extension_questions)
        return AppAnswer("extension", text, [f"applications/{a.id}/extension"])

    def _what_is(self, a) -> AppAnswer:
        s = self.k.sensors[a.circuit.sensor]
        text = (f"A pulse oximeter measures your heart rate (BPM) and the oxygen level in your blood (SpO2) from your fingertip. {a.science[1]} {a.science[2]} "
                f"The sensor turns that change into an electrical signal for the kit to read. {a.science[0]}")
        return AppAnswer("what_is", text, [f"sensors/{s.id}", f"applications/{a.id}/docs/lesson.md#4"], images=self._img("deck_page_18"))

    def _faq(self, a, msg: str) -> AppAnswer | None:
        t = " " + norm(msg) + " "
        best, score = None, 0
        for i, f in enumerate(a.faq, 1):
            for trig in [norm(x) for x in f.triggers] + [norm(f.q)]:
                if trig and f" {trig} " in t and len(trig) > score:
                    best, score = (i, f), len(trig)
        if not best:
            return None
        i, f = best
        return AppAnswer("faq", f.a, [f"applications/{a.id}/faq-{i}"])

    def images_for(self, sources: list[str]) -> list[dict]:
        """One related image for retrieved sections (the circuit diagram for wiring, the block program for code, ...)."""
        for src in sources:
            for a in self.apps.values():
                if src == f"applications/{a.id}/circuit":
                    return self._img(a.circuit.image)
                if src.startswith(f"applications/{a.id}/program") or "/line-by-line" in src or src.startswith("blocks/"):
                    return self._img("deck_page_11")
                if src.endswith("/steps") or src.endswith("/overview"):
                    return self._img("deck_page_6")
            if src.startswith("sensors/") and src.endswith("/measure"):
                return self._img("deck_page_18")
        return []
