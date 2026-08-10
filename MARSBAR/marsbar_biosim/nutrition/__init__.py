"""Everything BioSim cannot represent about food.

BioSim tracks calories per kilogram by crop type and nothing else -- no
protein, no fat, no carbohydrate, no micronutrient anywhere in the Java, and
unrecognised food silently becomes 1000 kcal/kg (CLAUDE.md guardrail 3).

The build spec scoped this package around calories and micronutrients. Rev E
section 1 makes MACRONUTRIENTS the sizing driver instead -- "Calories alone
under-determine the design" -- so `macros.py` comes first and is what the
reactor sizing trade is actually run against.

Micronutrients remain scoped and unresolved: Rev E section 11 item 2 leaves
crew micronutrient closure open, B12 has no in-situ source at all, and the
build spec requires sign-off on a defensible short list before tables are
built. No module here invents those values.
"""

from marsbar_biosim.nutrition.macros import (
    DietRollup,
    MacroStream,
    StreamMacros,
    diet_rollup,
)

__all__ = ["DietRollup", "MacroStream", "StreamMacros", "diet_rollup"]
