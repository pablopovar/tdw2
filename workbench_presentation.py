"""Deterministic, lossless human-readable rendering for SA feed results."""
import json
import re

_PROTOCOL_FIELDS = {"version", "status", "case", "action", "request",
                    "causation_id", "requested_by_message_id"}


def _label(key, labels):
    if key in labels:
        return labels[key]
    return re.sub(r"[_-]+", " ", key).strip().capitalize()


def _render(value, labels, indent=0):
    """Render every JSON value; never summarize or discard unknown fields."""
    pad = " " * indent
    if isinstance(value, dict):
        chunks = []
        for key, item in value.items():
            title = _label(key, labels)
            if isinstance(item, (dict, list)):
                chunks.append(f"{pad}{title}:")
                nested = _render(item, labels, indent + 2)
                if nested:
                    chunks.append(nested)
            elif isinstance(item, str) and ("\n" in item or key in {"text", "log", "output"}):
                chunks.append(f"{pad}{title}:")
                chunks.append(item)
            else:
                chunks.append(f"{pad}{title}: {json.dumps(item, ensure_ascii=False)}")
        return "\n".join(chunks)
    if isinstance(value, list):
        if not value:
            return f"{pad}(none)"
        chunks = []
        for index, item in enumerate(value, 1):
            if isinstance(item, (dict, list)):
                chunks.append(f"{pad}{index}.")
                chunks.append(_render(item, labels, indent + 2))
            else:
                chunks.append(f"{pad}{index}. {json.dumps(item, ensure_ascii=False)}")
        return "\n".join(chunks)
    return f"{pad}{json.dumps(value, ensure_ascii=False)}"


def present_sa_result(result, contract=None):
    """Produce a readable view of an existing SA result without changing it."""
    if not isinstance(result, dict):
        raise ValueError("SA result must be a JSON object.")
    presentation = (contract or {}).get("presentation", {})
    labels = presentation.get("labels", {})
    if not isinstance(labels, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                for k, v in labels.items()):
        raise ValueError("Action presentation labels must be a string map.")
    action = result.get("action", "SA result")
    title = presentation.get("title") or re.sub(r"[_-]+", " ", str(action)).strip().title()
    if result.get("status") == "error":
        message = result.get("error") or "Unknown Search Authority error."
        return f"{title}\nCould not complete: {message}"

    # Contracts may describe a compact, task-facing view of a result.  This is
    # intentionally data-driven: the renderer knows paths and display formats,
    # not action names or their semantics.
    fields = presentation.get("fields")
    if fields is not None:
        if not isinstance(fields, list):
            raise ValueError("Action presentation fields must be a list.")
        chunks = [title] if presentation.get("show_title", True) else []
        for field in fields:
            if not isinstance(field, dict):
                raise ValueError("Each action presentation field needs a path.")
            paths = field.get("paths", [field.get("path")])
            if (not isinstance(paths, list) or not paths or
                    not all(isinstance(path, str) for path in paths)):
                raise ValueError("Each action presentation field needs one or more paths.")
            value = None
            chosen_path = paths[0]
            for path in paths:
                candidate = result
                for part in path.split("."):
                    if not isinstance(candidate, dict) or part not in candidate:
                        candidate = None
                        break
                    candidate = candidate[part]
                if candidate is not None:
                    value, chosen_path = candidate, path
                    break
            if value is None:
                continue
            label = field.get("label") or _label(chosen_path.rsplit(".", 1)[-1], labels)
            display_format = field.get("format", "text")
            if display_format not in {"text", "verbatim", "yes-no", "list", "seconds"}:
                raise ValueError("Unsupported action presentation format.")
            if display_format == "verbatim":
                chunks.extend(("", f"{label}:", str(value)))
            elif display_format == "yes-no" and isinstance(value, bool):
                chunks.append(f"{label}: {'Yes' if value else 'No'}")
            elif display_format == "list" and isinstance(value, list):
                if not value:
                    chunks.append(f"{label}: None")
                else:
                    chunks.append(f"{label}:")
                    chunks.extend(f"- {item}" if isinstance(item, str)
                                  else f"- {json.dumps(item, ensure_ascii=False)}"
                                  for item in value)
            elif display_format == "seconds":
                try:
                    rendered = f"{float(value):.3f} seconds"
                except (TypeError, ValueError):
                    raise ValueError("Seconds presentation fields must be numeric.")
                chunks.append(f"{label}: {rendered}")
            else:
                rendered = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                chunks.append(f"{label}: {rendered}")
        return "\n".join(chunks)

    # The protocol envelope and echoed request are already visible on the raw
    # SA turn. The fallback focuses on returned result fields, retaining every
    # field that is not protocol metadata.
    payload = {key: value for key, value in result.items() if key not in _PROTOCOL_FIELDS}
    chunks = [title]
    if result.get("status") == "ok":
        chunks.append("Completed successfully.")
    elif result.get("status") == "error" and result.get("error"):
        chunks.append(f"Could not complete: {result['error']}")
        payload.pop("error", None)
    if payload:
        chunks.extend(("", _render(payload, labels)))
    return "\n".join(chunks)
