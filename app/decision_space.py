
# app/decision_space.py

ACTION_MAPPING = {
    "invoke": [
        {
            "action": "invoke",
            "label": "Invoke control"
        }
    ],
    "toggle": [
        {
            "action": "toggle",
            "label": "Toggle control"
        }
    ],
    "expand_collapse": [
        {
            "action": "expand",
            "label": "Expand control"
        },
        {
            "action": "collapse",
            "label": "Collapse control"
        }
    ],
    "value": [
        {
            "action": "get_value",
            "label": "Read value"
        },
        {
            "action": "set_value",
            "label": "Set value",
            "requires_input": True
        }
    ],
    "text": [
        {
            "action": "read_text",
            "label": "Read text"
        }
    ],
    "scroll": [
        {
            "action": "scroll",
            "label": "Scroll control",
            "requires_input": True
        }
    ],
    "selection_item": [
        {
            "action": "select",
            "label": "Select item"
        }
    ],
    "selection": [
        {
            "action": "get_selection",
            "label": "Read selection"
        }
    ],
    "range_value": [
        {
            "action": "get_range_value",
            "label": "Read range value"
        },
        {
            "action": "set_range_value",
            "label": "Set range value",
            "requires_input": True
        }
    ]
}


def build_decision_space(controls):
    choices = []

    for control in controls:
        # Only consider visible, enabled controls
        if not control.get("visible", False):
            continue

        if not control.get("enabled", False):
            continue

        patterns = control.get("supported_patterns", {})

        for pattern, actions in ACTION_MAPPING.items():

            if not patterns.get(pattern, False):
                continue

            for action_info in actions:
                action = action_info["action"]

                choices.append({
                    "id": f"control_{control['id']}_{action}",
                    "control_id": control["id"],
                    "control_name": control.get("name", ""),
                    "control_type": control.get("control_type", ""),
                    "action": action,
                    "label": (
                        f"{action_info['label']}: "
                        f"{control.get('name') or control.get('control_type')}"
                    ),
                    "requires_input": action_info.get(
                        "requires_input", False
                    )
                })

    # System-level choices
    choices.extend([
        {
            "id": "system_wait",
            "control_id": None,
            "action": "wait",
            "label": "Wait and observe again",
            "requires_input": False
        },
        {
            "id": "system_human",
            "control_id": None,
            "action": "human_handover",
            "label": "Request human intervention",
            "requires_input": False
        },
        {
            "id": "system_complete",
            "control_id": None,
            "action": "complete",
            "label": "Task completed",
            "requires_input": False
        },
    ])

    return {
        "total_choices": len(choices),
        "choices": choices
    }
