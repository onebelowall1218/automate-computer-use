NEED_VLM, NOT_ON_SCREEN = "need_vlm", "not_on_screen"
EXTRA_OPTIONS = 2
LABEL_CHARS = 50
GUIDANCE = ("Image 1 is the screen, image 2 is the same screen with numbered boxes. Option m<N> is box N. Choose the box whose element "
            "the next step should act on. Choose need_vlm only if the element is on screen but has no box, and not_on_screen only if "
            "it is not on screen at all.")


def candidates(elements, limit):
    """At most `limit` elements to offer: labelled controls first, then other labelled text, then unlabelled controls."""
    ranked = sorted(elements, key=lambda e: (not (e.label and e.interactive), not e.label, not e.interactive, -e.confidence))
    return sorted(ranked[:limit], key=lambda e: e.id)


def criteria_for(offered):
    options = {f"m{e.id}": f"{e.label[:LABEL_CHARS] or 'no text'} [{e.kind}]" for e in offered}
    options[NEED_VLM] = "The element is on screen but has no numbered box: ask a vision model to find it"
    options[NOT_ON_SCREEN] = "The element is not on screen"
    return options


def choose_element(ask, scene, instruction, history, images, limit):
    """Ask the decision model (`ask` records the call) which box to act on, with at most `limit` options.

    Returns an Element, NEED_VLM, or None when the element is not on screen.
    """
    offered = candidates(scene.elements, limit - EXTRA_OPTIONS)
    state = {"instruction": instruction, "previous_actions_and_observations": history, "selection_guidance": GUIDANCE}
    choice, _ = ask(images, "element_selection", state, "Pick the box to act on for the next step.", criteria_for(offered))
    if choice == NEED_VLM:
        return NEED_VLM
    return next((e for e in offered if f"m{e.id}" == choice), None)
