"""Shared types, question patterns and fixed texts of the application assistant."""

import re
from dataclasses import dataclass, field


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
