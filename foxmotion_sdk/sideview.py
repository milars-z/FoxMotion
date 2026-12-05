"""Prompt and export recipes for compact, right-facing side-scrolling sprites."""

from typing import Literal

from pydantic import Field

from .models import Recipe, Strict


class SideView(Strict):
    """Select one approved right-facing reference from a character's manifest images."""

    action: Literal["walk", "attack"]
    equipment: Literal["hammer_shield", "drumsticks", "custom"]
    reference_index: int = Field(0, ge=0, le=8)
    contact_pose_index: int | None = Field(None, ge=0, le=8)
    instruction: str = Field("", max_length=1200)

    def defaults(self, description: str, background: str) -> dict:
        walk = self.action == "walk"
        contact = self.contact_pose_index is not None
        parts = [
            (
                "Side-scrolling game sprite. One character in strict RIGHT-facing profile, "
                "seen by a fixed orthographic side camera. Match this character's original "
                "head-to-body ratio, torso, thigh and shin lengths, footwear and garment hem "
                "throughout. Keep the entire body and equipment inside the frame at constant "
                "scale. Preserve joint lengths, colours, costume and silhouette."
            ),
            (
                f"Uniform flat {background} chroma-key plate, shadowless, with crisp silhouettes, "
                "no ground, lettering, motion trails or impact effects."
            ),
        ]
        if walk:
            parts.append(
                "Walk sideways across the screen toward the right in one complete stride cycle. "
                "First the near foot leads and takes weight; the far knee lifts, the far foot "
                "passes and lands ahead. Then reverse the support roles. Show two distinct "
                "contacts and two passing poses with separation between the feet. Keep the "
                "camera fixed and the sole of each supporting foot on a level ground line."
            )
        else:
            parts.append(
                "One clearly readable attack toward screen RIGHT. Both feet are planted. "
                "Anticipate, strike out in front of the body, then recoil and return to the starting "
                "guard. Preserve the right-facing profile during all phases."
            )
        if self.equipment == "hammer_shield":
            parts.append(
                "One solid rectangular cuboid hammer head on its original straight short grip, "
                "one faceted shield on the other arm. Lock the handle and head into a single "
                "rigid object. Keep the flat end caps, rectangular head dimensions and grip "
                "length unchanged. The two end plates lie on one straight axis, one at "
                "each end of the block. The shaft meets its midpoint perpendicularly "
                "as a T. Rotate all three together. The same hand stays on the same grip."
            )
            if not walk:
                parts.append(
                    "A heavy overhead hammer SMASH. Lift the block above the helmet, pause "
                    "at the top, then swing the entire rigid hammer through a broad descending "
                    "arc to a low contact point in front of the forward boot. The shaft "
                    "rotates with the head around the gripping hand. Show the two flat "
                    "faces and round central bolt. Compress the knees at impact, settle "
                    "briefly and recover the guard. Keep the shield tucked to the far side."
                )
        elif self.equipment == "drumsticks":
            parts.append(
                "Exactly TWO straight turquoise drumsticks in total: ONE in the near hand "
                "and ONE in the far hand. Each rod has one visible tip and remains connected "
                "to its own grip; preserve rod length, thickness and colour. Separate the "
                "two silhouettes. The waist drum stays strapped in front."
            )
            if not walk:
                parts.append(
                    "Two distinct drum strikes toward the right. The near wrist pivots its "
                    "rod down onto the near rim and rebounds while the far stick remains "
                    "visibly raised. Then the far wrist taps the far rim while the near "
                    "stick remains raised. Rotate each rod as one straight rigid piece. "
                    "Keep the tips apart throughout the two taps."
                )
        else:
            parts.append(
                "Preserve each reference prop's count, grip, shape and attachment."
            )
        if contact:
            parts.append(
                "Picture 1 shows the ready pose. Picture 2 shows the same figure at "
                "the contact pose. Follow the two photographed poses in order, "
                "hold the second briefly, then return to the first."
            )
        parts.extend([description, self.instruction])
        return {
            "direction": "右",
            "displacement": walk,
            "fixed_root": not walk,
            "route": "reference",
            "profile": "ref2va_turbo",
            "resolution": "864x480",
            "duration": 2,
            "steps": 4,
            "prompt_override": " ".join(filter(None, parts)),
            "recipe": Recipe(
                animation_name=self.action + "_right",
                width=864,
                square_size=256,
                count=24,
                fps=12,
                key=background,
                tolerance=70,
                softness=45,
                border_only=False,
                despill=1,
                align="root_x" if walk else "none",
                loop=walk,
                remove_loop_duplicate=False,
            ),
        }
