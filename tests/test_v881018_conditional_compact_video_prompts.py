from __future__ import annotations

import ast
import difflib
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")


def _load_prompt_compactor():
    wanted_assignments = {
        "FLOW_VIDEO_OUTPUT_MARKER",
        "FLOW_VIDEO_OUTPUT_DIRECTIVE",
        "FLOW_VIDEO_OUTPUT_RETRY_DIRECTIVE",
        "MINOR_FULL_CLOTHING_RULE",
        "FLOW_VIDEO_PROMPT_COMPACTION_VERSION",
    }
    wanted_functions = {
        "_is_minor_character",
        "_flow_video_strip_marker_paragraphs",
        "_flow_video_character_records",
        "_flow_video_name_is_in_scene",
        "compact_flow_video_prompt",
    }
    nodes = []
    found_assignments = set()
    found_functions = set()
    for node in MODULE.body:
        if isinstance(node, ast.Assign):
            names = {
                target.id for target in node.targets
                if isinstance(target, ast.Name)
            }
            if names & wanted_assignments:
                nodes.append(node)
                found_assignments.update(names & wanted_assignments)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted_functions:
            nodes.append(node)
            found_functions.add(node.name)
    assert found_assignments == wanted_assignments, (
        f"Missing required prompt constants: {sorted(wanted_assignments - found_assignments)}"
    )
    assert found_functions == wanted_functions, (
        f"Missing prompt compactor functions: {sorted(wanted_functions - found_functions)}"
    )
    namespace = {"re": re, "Path": Path, "Any": Any}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "flow_prompt_compactor.py", "exec"), namespace)
    return namespace


NS = _load_prompt_compactor()
compact = NS["compact_flow_video_prompt"]
OUTPUT_MARKER = NS["FLOW_VIDEO_OUTPUT_MARKER"]


def test_version_marker_and_final_submission_integration():
    assert 'PIPELINE_VERSION = "2026-12-31-V88.10.18-CONDITIONAL-COMPACT-VIDEO-PROMPTS"' in SOURCE
    method_start = SOURCE.index("async def _generate_ready_tile_with_retry")
    method_end = SOURCE.find("\n    async def ", method_start + 1)
    method_source = SOURCE[method_start:method_end if method_end >= 0 else None]
    assert "compact_flow_video_prompt(" in method_source
    assert "reference_images=reference_images" in method_source
    assert "intro_silent_visual=intro_silent_visual" in method_source


def test_object_only_scene_does_not_receive_irrelevant_character_safety_blocks():
    prompt = """
MANDATORY VIDEO OUTPUT — Generate an actual playable 8-second VIDEO with continuous movement.

Photorealistic live-action close-up of a dark red wine bottle beside a clear vase of white chrysanthemums on a white linen tablecloth. Warm pendant light; a subtle camera slide and gently moving candle flame.

- PROJECT CONTEXT LOCK: contemporary Polish suburban dining room.
- CAST LOCK: STRICTLY ZERO PEOPLE: no human figures, hands, silhouettes or reflections.
- NATURAL FACE SHADOW: visible faces retain contours and natural shadow detail.
- CHARACTER CONTINUITY: preserve age, face, hair and wardrobe.
V88.2.1 LOCATION LOCK: Karolina's dining room, heavy oak table, white linen, slate gray walls, warm pendant lamp.

YOUTUBE CONTENT SAFETY CONSTRAINTS — these rules override conflicting details:
- Children must be fully clothed and protected.
- Pregnant adults must be treated respectfully.
- Animals must not be harmed or distressed.

MINOR FULL-CLOTHING REQUIREMENT: every child must be fully clothed.
ANIMAL-SIMILE NON-MATERIALIZATION: never materialize comparisons as animals.
VISIBLE SCENE TEXT LANGUAGE: Polish. No incidental writing; any essential physical text is natural Polish only.
FLOW VIDEO AUDIO POLICY — Prefer silence or soft room ambience.
INTRO SILENT-VISUAL POLICY — all visible mouths stay closed.
VEO SILENT VISUAL-ONLY LOCK — no sound, audio, speech or dialogue.
""".strip()
    result = compact(prompt)

    assert result.count(OUTPUT_MARKER) == 1
    assert result.count("FLOW VIDEO AUDIO POLICY —") == 1
    assert "wine bottle" in result and "white chrysanthemums" in result
    assert "Karolina's dining room" in result
    assert "VISIBLE SCENE TEXT LANGUAGE: Polish" in result
    assert "STRICTLY ZERO PEOPLE" in result
    assert "MINOR FULL-CLOTHING REQUIREMENT" not in result
    assert "ANIMAL SAFETY" not in result
    assert "NATURAL FACE SHADOW" not in result
    assert "INTRO SILENT-VISUAL POLICY" not in result
    assert "PREGNANCY SAFETY" not in result


def test_minor_scene_gets_full_clothing_and_vulnerable_frame_locks():
    prompt = """
A 13-year-old boy sits quietly at the oak dining table, listening to his mother. Warm evening light, restrained three-quarter shot.

- CAST LOCK: CAST=SUPPORTING is binding: show only the assigned people.
YOUTUBE CONTENT SAFETY CONSTRAINTS — children must be safe.
MINOR FULL-CLOTHING REQUIREMENT: every child is fully clothed in complete age-appropriate attire.
VISIBLE SCENE TEXT LANGUAGE: Polish. Do not add text.
""".strip()
    result = compact(prompt)

    assert "MINOR FULL-CLOTHING REQUIREMENT" in result
    assert "MINOR FRAME SAFETY" in result
    assert "VULNERABLE-SUBJECT FRAME LOCK" in result
    assert "CAST=SUPPORTING" in result
    assert "NATURAL FACE SHADOW" in result


def test_animal_and_sensitive_topic_rules_are_added_only_when_relevant():
    prompt = """
A calm brown dog rests on a clean blanket after being rescued from neglect. An adult caregiver places a bowl of water nearby. Peaceful, safe environment.

- CAST LOCK: CAST=SUPPORTING.
YOUTUBE CONTENT SAFETY CONSTRAINTS — animals must not be harmed or distressed.
VISIBLE SCENE TEXT LANGUAGE: Polish.
""".strip()
    result = compact(prompt)

    assert "ANIMAL SAFETY" in result
    assert "SENSITIVE TOPIC HANDLING" in result
    assert "MINOR FULL-CLOTHING REQUIREMENT" not in result
    assert "PREGNANCY SAFETY" not in result


def test_animal_simile_does_not_trigger_real_animal_safety():
    prompt = """
A woman watches her son across the dining table with a gaze like a bird of prey. Her lips remain closed. Warm pendant light, restrained three-quarter shot.

- CAST LOCK: CAST=SUPPORTING is binding.
VISIBLE SCENE TEXT LANGUAGE: Polish.
""".strip()
    result = compact(prompt)

    assert "METAPHOR LOCK" in result
    assert "ANIMAL SAFETY" not in result


def test_character_reference_is_identity_only_and_compaction_is_idempotent():
    prompt = """
REFERENCE-DRIVEN VIDEO MOTION — use attached references to preserve identity and create real motion.

Photorealistic live-action three-quarter shot. Weronika Sadowska, a 38-year-old woman in elegant casual knitwear, turns her head slightly at the oak dining table, maintaining a gentle closed-mouth smile. Warm pendant light reflects from dinnerware.

CANONICAL CHARACTER IDENTITY LOCK — selected identities below are fixed. Never redesign face, age, hair, eyes or body type.
Weronika Sadowska: 38-year-old woman; fair skin; styled hair; sharp observant eyes; average build; elegant casual knitwear.

- CAST LOCK: CAST=SUPPORTING is binding.
VIDEO CHARACTER REFERENCE IS IDENTITY-ONLY — use references only for identity.
SHOT FRAMING — MEDIUM THREE-QUARTER VIEW: natural side angle, off-axis subject, visible environment.
YOUTUBE CONTENT SAFETY CONSTRAINTS — general-audience only.
INTRO SILENT-VISUAL POLICY — keep lips closed and still.
VEO SILENT VISUAL-ONLY LOCK — silent visual-only video.
""".strip()
    result = compact(prompt, reference_images=[Path("weronika_reference.jpg")])
    repeated = compact(result, reference_images=[Path("weronika_reference.jpg")])

    assert result.count("VIDEO CHARACTER REFERENCE IS IDENTITY-ONLY") == 1
    assert "REFERENCE-DRIVEN VIDEO MOTION" not in result
    assert "SHOT FRAMING — MEDIUM THREE-QUARTER VIEW" in result
    assert "CANONICAL CHARACTER IDENTITY LOCK — preserve each selected character" in result
    assert "INTRO SILENT-VISUAL POLICY" not in result
    assert result == repeated, "\\n".join(difflib.unified_diff(
        result.splitlines(), repeated.splitlines(),
        fromfile="first_compaction", tofile="second_compaction", lineterm="",
    ))


def test_retry_after_wrong_media_type_keeps_one_stronger_video_directive():
    prompt = """
MANDATORY VIDEO OUTPUT — RETRY AFTER WRONG MEDIA TYPE. The previous result was an IMAGE and is not acceptable.

A ceramic cup stands on a wooden windowsill as rain moves down the glass. Slow camera push.
""".strip()
    result = compact(prompt)

    assert result.count(OUTPUT_MARKER) == 1
    assert "RETRY AFTER WRONG MEDIA TYPE" in result
    assert "previous result was an IMAGE" in result
    assert "Generate an actual playable 8-second VIDEO" not in result


def main():
    test_version_marker_and_final_submission_integration()
    test_object_only_scene_does_not_receive_irrelevant_character_safety_blocks()
    test_minor_scene_gets_full_clothing_and_vulnerable_frame_locks()
    test_animal_and_sensitive_topic_rules_are_added_only_when_relevant()
    test_animal_simile_does_not_trigger_real_animal_safety()
    test_character_reference_is_identity_only_and_compaction_is_idempotent()
    test_retry_after_wrong_media_type_keeps_one_stronger_video_directive()
    print("V88.10.18 conditional compact Flow video prompt regressions: PASS")


if __name__ == "__main__":
    main()
