"""Keep Dreamina CLI profiles bound to the same platform identity across edits and restores."""
import re
from uuid import NAMESPACE_URL, uuid5


TYPE = 'dreamina-cli'
PROFILE_ID = re.compile(r'[a-z0-9-]{1,64}')
IDENTITY = re.compile(r'[a-f0-9]{64}')


def same_identity(first, second):
    return (first.get('type') == second.get('type') == TYPE
            and first.get('dreaminaIdentity') and first['dreaminaIdentity'] == second.get('dreaminaIdentity'))


def active_peer(account, records):
    return any(other['id'] != account['id'] and not other.get('disabled') and same_identity(account, other)
               for other in records)


def validate_binding(account, records, *, authorizing=False):
    current = next((c for c in records if c['id'] == account['id']), None)
    if current and TYPE in (account['type'], current.get('type')) and not same_identity(account, current):
        raise ValueError('这个连接已绑定其他账号，请新增一条连接。')
    if account['type'] != TYPE:
        return
    # Previously duplicated active rows stay editable. Only registration or activation
    # can introduce an additional active profile for the same platform identity.
    activating = not account.get('disabled') and (not current or current.get('disabled'))
    if (authorizing or activating) and active_peer(account, records):
        raise ValueError('此 Dreamina 账号已添加，请在授权页登录另一个账号。')


def restored(account, records, *, frozen_only=False):
    """Return the destination record and whether this restore put a profile on hold."""
    by_id = {record['id']: record for record in records}
    original = account['id']
    destination = original
    attempt = 0
    while destination in by_id:
        current = by_id[destination]
        if same_identity(account, current):
            return current, False
        # The existing CLI profile belongs to someone else. Reserve a stable local
        # ID for the restored settings and receipts until the user authorizes it.
        destination = uuid5(NAMESPACE_URL, f'longlong/dreamina/{original}/{account["dreaminaIdentity"]}/{attempt}').hex
        attempt += 1
    if frozen_only or destination != original or active_peer(account, records):
        return dict(account, id=destination, disabled=True), not account.get('disabled')
    return account, False
