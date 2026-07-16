# xpedition_manager/__init__.py
from .manager import XpeditionManager
from .skill_generator import SkillGenerator, generate_skill, KNOWN_PROGIDS

__all__ = ["XpeditionManager", "SkillGenerator", "generate_skill", "KNOWN_PROGIDS"]
