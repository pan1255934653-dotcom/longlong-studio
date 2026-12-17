"""Revision-scoped JSON edits, including project additions at the end of the list."""


def copy_json_tree(value):
    """Copy independent containers of a JSON tree; scalars are immutable."""
    if type(value) is dict:
        return {key: copy_json_tree(child) if type(child) is dict or type(child) is list else child
                for key, child in value.items()}
    if type(value) is list:
        return [copy_json_tree(child) if type(child) is dict or type(child) is list else child
                for child in value]
    return value


def preserve_number_forms(stored, incoming):
    """JS has one Number type. Keep unchanged Python numbers in frozen inputs."""
    if type(stored) is not type(incoming):
        if type(stored) is float and type(incoming) is int and stored == incoming:
            return stored
        return incoming
    if isinstance(incoming, dict):
        if stored.get('id') != incoming.get('id'):
            return incoming
        for key in incoming:
            if key in stored:
                incoming[key] = preserve_number_forms(stored[key], incoming[key])
    elif isinstance(incoming, list):
        # Drafts, episodes and shots may have been reordered or removed.
        by_id = {}
        for entry in stored:
            if isinstance(entry, dict) and isinstance(entry.get('id'), str):
                key = entry['id']
                by_id[key] = entry if key not in by_id else None
        for i, item in enumerate(incoming):
            if isinstance(item, dict) and isinstance(item.get('id'), str):
                previous = by_id.get(item['id'])
            elif len(stored) == len(incoming):
                previous = stored[i]
            else:
                continue
            incoming[i] = preserve_number_forms(previous, item)
    return incoming


def apply(state, edits, *, project_append=False, preserve_numbers=False):
    if not isinstance(edits, list):
        raise ValueError('工作区修改必须是数组。')
    for edit in edits:
        if not isinstance(edit, list) or len(edit) not in (1, 2) or not isinstance(edit[0], list) or not edit[0]:
            raise ValueError('工作区修改路径无效。')
        parent = state
        path = edit[0]
        for index, key in enumerate(path):
            last = index == len(edit[0]) - 1
            if isinstance(parent, list):
                if (project_append and path == ['projects', key] and last and type(key) is int
                        and key == len(parent) and len(edit) == 2):
                    parent.append(copy_json_tree(edit[1]) if preserve_numbers else edit[1])
                    break
                if type(key) is not int or not 0 <= key < len(parent) or (last and len(edit) == 1):
                    raise ValueError('工作区数组位置无效。')
            elif not isinstance(parent, dict) or not isinstance(key, str):
                raise ValueError('工作区字段无效。')
            elif key not in parent and (not last or len(edit) == 1):
                raise ValueError('工作区字段不存在。')
            if not last:
                parent = parent[key]
            elif len(edit) == 1:
                del parent[key]
            elif preserve_numbers:
                previous = parent[key] if isinstance(parent, list) or key in parent else None
                parent[key] = preserve_number_forms(previous, copy_json_tree(edit[1]))
            else:
                parent[key] = edit[1]


def differences(before, after):
    result = []

    def visit(old, new, path):
        if type(old) is not type(new):
            result.append([path, new])
        elif isinstance(old, dict):
            for key in old.keys() - new.keys():
                result.append([path + [key]])
            for key, value in new.items():
                if key in old:
                    if old[key] is not value:
                        visit(old[key], value, path + [key])
                else:
                    result.append([path + [key], value])
        elif isinstance(old, list) and len(old) == len(new):
            for index, (left, right) in enumerate(zip(old, new)):
                if left is not right:
                    visit(left, right, path + [index])
        elif old != new:
            result.append([path, new])

    visit(before, after, [])
    return result
