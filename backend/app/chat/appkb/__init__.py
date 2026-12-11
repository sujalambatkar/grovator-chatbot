"""Application assistant: entity detection + deterministic, structured answers from the file-based knowledge base.

Anything that must be exactly right (wiring tables, block order, code, thresholds, "not documented yet") is built from the YAML
here, in code: 0 LLM tokens and nothing the model could get wrong. Everything else falls through to retrieval (grounded
answers) or to the general-knowledge path.
"""
import re
from app.chat.faq import FaqIndex
from knowledge.loader import Knowledge
from app.chat.appkb.common import _ALL_BLOCKS, GENERAL_CUE, NOT_DOCUMENTED, AppAnswer, Entities, with_health_note  # noqa: F401 - public names
from app.chat.appkb.detection import DetectionMixin
from app.chat.appkb.blocks import BlocksMixin
from app.chat.appkb.verdicts import VerdictsMixin
from app.chat.appkb.questions import QuestionsMixin
from app.chat.appkb.projects import ProjectKnowledgeMixin
from app.chat.appkb.sensors import SensorsMixin
from app.chat.appkb.answers import AnswersMixin
from app.chat.appkb.lessons import LessonsMixin


class AppKB(DetectionMixin, BlocksMixin, VerdictsMixin, QuestionsMixin, ProjectKnowledgeMixin, SensorsMixin, AnswersMixin, LessonsMixin):
    def __init__(self, k: Knowledge) -> None:
        self.k = k
        self.apps = k.applications
        self._strong: list[tuple[re.Pattern, str, str]] = []
        self._weak: list[tuple[re.Pattern, str]] = []
        self._single_words: dict[str, tuple[str, str]] = {}
        self._build()
        self.faq = FaqIndex(list(k.faq.values()))
