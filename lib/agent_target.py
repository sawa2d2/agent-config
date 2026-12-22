"""Shared fenced agent-target and ATX heading parser for routing and plan views."""
import re
import shlex

class Invalid(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise Invalid(message)


def scopes(lines):
    nodes = [{"parent": None, "config": None, "start": 0, "end": len(lines), "level": 0, "title": ""}]
    stack = [(0, 0)]
    owners, config_lines = [], set()
    fenced_lines = set()
    fence = None
    fields = None
    owner = None
    for index, line in enumerate(lines):
        if fence:
            fenced_lines.add(index)
            closing = re.fullmatch(r" {0,3}" + re.escape(fence[0]) + "{" + str(fence[1]) + r",}\s*", line)
            if fields is not None:
                config_lines.add(index)
                if not closing and line.strip():
                    if line.strip() == 'ignore':
                        require('ignore' not in fields, f"Duplicate ignore directive at line {index + 1}")
                        fields['ignore'] = True
                    else:
                        match = re.fullmatch(r"[ \t]*(path|branch|use|lead|push|merge|verify|verify-cache)[ \t]*:[ \t]*(\S(?:.*\S)?)[ \t]*", line)
                        require(match, f"Malformed agent-target field at line {index + 1}")
                        key, value = match.groups()
                        require(key not in fields, f"Duplicate field {key} at line {index + 1}")
                        require(key != "push" or value == "deny", "push must be deny")
                        require(key != "merge" or value in ("manual", "auto"), "merge must be manual or auto")
                        fields[key] = value
                        nodes[owner]["field_lines"][key] = index + 1
            if closing:
                if fields is not None:
                    require(fields, "Empty agent-target block")
                    require(not ("branch" in fields and "use" in fields), "branch and use are mutually exclusive")
                    require((fields.get("merge") == "auto") == ("verify" in fields),
                            "merge: auto requires verify: COMMAND (and vice versa)")
                    if "verify" in fields:
                        require(bool(shlex.split(fields["verify"])), "verify must be a nonempty command")
                    if "verify-cache" in fields:
                        require(fields.get("merge") == "auto" and bool(shlex.split(fields["verify-cache"])),
                                "verify-cache requires merge: auto and a nonempty environment fingerprint command")
                    nodes[owner]["config"] = fields
                fence, fields = None, None
        else:
            heading = re.match(r"^ {0,3}(#{1,6})(?:[ \t]+|$)", line)
            if heading:
                level = len(heading[1])
                while stack[-1][0] >= level:
                    _, closed = stack.pop()
                    nodes[closed]["end"] = index
                title = re.sub(r"[ \t]+#+[ \t]*$", "", line[heading.end():]).strip()
                nodes.append({"parent": stack[-1][1], "config": None, "start": index,
                              "end": len(lines), "level": level, "title": title, "field_lines": {}})
                stack.append((level, len(nodes) - 1))
            opening = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
            if opening:
                fenced_lines.add(index)
                marker, info = opening.groups()
                fence = (marker[0], len(marker))
                if info.strip() == "agent-target":
                    owner = stack[-1][1]
                    require(owner != 0, "agent-target must be under an ATX heading")
                    require(nodes[owner]["config"] is None, "Multiple agent-target blocks in one heading scope")
                    fields = {}
                    config_lines.add(index)
        owners.append(stack[-1][1])
    require(fields is None, "Unclosed agent-target fence")
    resolved = []
    for owner in owners:
        while owner and nodes[owner]["config"] is None:
            owner = nodes[owner]["parent"]
        resolved.append(owner)
    return nodes, resolved, config_lines, fenced_lines


def default_push(nodes, owner):
    while owner:
        config = nodes[owner]['config'] or {}
        if config.get('push') == 'deny':
            return 'deny'
        owner = nodes[owner]['parent']
    return None


def auto_merge(nodes, owner):
    """Opt-in is local to the explicit target; inherited deny always wins."""
    fields = nodes[owner]["config"] or {}
    if fields.get("merge") == "auto" and default_push(nodes, owner) != "deny":
        return shlex.split(fields["verify"])
    return None


def verification_cache(nodes, owner):
    fields = nodes[owner]["config"] or {}
    return shlex.split(fields["verify-cache"]) if auto_merge(nodes, owner) and "verify-cache" in fields else None


def omitted_lines(nodes):
    omitted = set()
    for node in nodes[1:]:
        if node['title'] in ('Inbox', 'Uncategorized') or (node['config'] or {}).get('ignore'):
            omitted.update(range(node['start'], node['end']))
    return omitted


def read_view(text):
    lines = text.splitlines(keepends=True)
    nodes, _, _, _ = scopes(text.splitlines())
    omitted = omitted_lines(nodes)
    return ''.join(line for index, line in enumerate(lines) if index not in omitted)


def path_inventory(text):
    from agent_cockpit import directory
    nodes, _, _, _ = scopes(text.splitlines())
    omitted = omitted_lines(nodes)
    paths = []
    for node in nodes[1:]:
        if node['start'] in omitted:
            continue
        fields = node['config'] or {}
        for field in ('path', 'lead'):
            if field in fields:
                path = directory(fields[field])
                paths.append(dict(field=field, path=str(path), line=node['field_lines'][field],
                                  exists=path.exists(), directory=path.is_dir()))
    return dict(paths=paths)


def append_item(text, item, multiline=False):
    require(item.strip() and not any(c in item for c in ('\r\0' if multiline else '\r\n\0')),
            'add requires nonempty text' if multiline else 'add requires one nonempty line')
    nodes, _, _, _ = scopes(text.splitlines())
    sections = [node for node in nodes[1:] if node['title'] in ('Inbox', 'Uncategorized')]
    require(len(sections) <= 1, 'Multiple Inbox or Uncategorized sections; choose one before adding')
    newline = '\r\n' if '\r\n' in text else '\n'
    item = (newline + '  ').join(item.split('\n'))
    lines = text.splitlines(keepends=True)
    if sections:
        index = sections[0]['end']
        if index and not lines[index - 1].endswith(('\n', '\r')):
            lines[index - 1] += newline
        lines.insert(index, '- ' + item + newline)
        return ''.join(lines)
    return text + (newline if text and not text.endswith(('\n', '\r')) else '') + (newline if text else '') + '# Inbox' + newline + '- ' + item + newline
