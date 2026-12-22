"""Planning du scan automatique au format cron (cinq champs : minute, heure, jour du mois, mois, jour de la semaine),
à l'heure du serveur (variable TZ du conteneur). Exemples : « 0 4 * * * » tous les jours à 4 h, « 30 2 * * 1 » le
lundi à 2 h 30, « 0 */6 * * * » toutes les 6 heures.

Syntaxe reconnue : *, nombre, intervalle a-b, pas */n ou a-b/n, listes séparées par des virgules ; jour de la semaine
0 à 7 (0 et 7 : dimanche). Comme cron : si le jour du mois et le jour de la semaine sont tous deux restreints, l'un
OU l'autre suffit."""
import time
from datetime import datetime, timedelta

_FIELDS = ((0, 59), (0, 23), (1, 31), (1, 12), (0, 7))


def _field(text: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in text.split(","):
        rng, _, step = part.partition("/")
        n = int(step) if step else 1
        if n < 1:
            raise ValueError(part)
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            a, b = (int(x) for x in rng.split("-", 1))
        else:
            a = int(rng)
            b = hi if step else a
        if not (lo <= a <= b <= hi):
            raise ValueError(part)
        out.update(range(a, b + 1, n))
    return out


def parse(expr: str) -> tuple[set[int], ...]:
    """Champs d'une expression ; ValueError si elle n'est pas valable."""
    parts = str(expr or "").split()
    if len(parts) != 5:
        raise ValueError(expr)
    minute, hour, dom, month, dow = (_field(p, lo, hi) for p, (lo, hi) in zip(parts, _FIELDS, strict=True))
    if 7 in dow:
        dow = (dow - {7}) | {0}
    # Champ jour restreint ou non (« * » ou « */1 ») : sert à la règle « l'un ou l'autre » de cron
    return minute, hour, dom, month, dow, {parts[2].split("/")[0] != "*"}, {parts[4].split("/")[0] != "*"}


def clean(expr) -> str:
    """Expression valable, espaces normalisés ; chaîne vide sinon."""
    text = " ".join(str(expr or "").split())
    try:
        parse(text)
    except ValueError:
        return ""
    return text


def next_after(expr: str, after: float) -> float | None:
    """Premier passage strictement après l'instant donné (secondes depuis 1970), à l'heure locale ; None si aucun
    dans les quatre ans (31 février…)."""
    minute, hour, dom, month, dow, dom_set, dow_set = parse(expr)
    dom_r, dow_r = True in dom_set, True in dow_set
    t = datetime.fromtimestamp(after).replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = t + timedelta(days=366 * 4)
    while t < end:
        if t.month not in month:
            t = (t.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
            continue
        wd = (t.weekday() + 1) % 7  # lundi 0 chez Python, dimanche 0 chez cron
        day_ok = (t.day in dom or wd in dow) if dom_r and dow_r else (t.day in dom and wd in dow)
        if not day_ok:
            t = t.replace(hour=0, minute=0) + timedelta(days=1)
            continue
        if t.hour not in hour:
            t = t.replace(minute=0) + timedelta(hours=1)
            continue
        if t.minute not in minute:
            t += timedelta(minutes=1)
            continue
        return time.mktime(t.timetuple())
    return None
