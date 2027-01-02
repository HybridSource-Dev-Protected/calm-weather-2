"""History of tier increases for saved predictions.

A predictions row keeps the time of its FIRST detection and the highest tier the
storm reached. Each increase is recorded here with its own time, so stats can give
credit for the first detection without implying the later tier applied from the start.
"""

RANK = {'low': 1, 'moderate': 2, 'high': 3, 'extreme': 4}

# Time a row was last raised, or its first detection. Needs `predictions` unaliased.
LAST_CHANGE_SQL = ("COALESCE((SELECT MAX(h.changed_at) FROM prediction_tier_history h "
                   "WHERE h.prediction_id = predictions.id), predictions.timestamp)")


def ensure_schema(cursor):
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS prediction_tier_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prediction_id TEXT NOT NULL,
            changed_at TEXT NOT NULL,
            from_tier TEXT,
            to_tier TEXT NOT NULL,
            from_chance INTEGER,
            to_chance INTEGER
        )''')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_tier_history_pred '
                   'ON prediction_tier_history (prediction_id, changed_at)')


def is_increase(old_tier, new_tier):
    return RANK.get((new_tier or '').lower(), 0) > RANK.get((old_tier or '').lower(), 0)


def record_increase(cursor, prediction_id, new_tier, new_chance, changed_at):
    """Raise a saved prediction's tier and note when. The first-detection time stays."""
    old = cursor.execute('SELECT risk_level, formation_chance FROM predictions WHERE id = ?',
                         (prediction_id,)).fetchone()
    if not old or not is_increase(old[0], new_tier):
        return False
    new_chance = min(100, max(0, int(new_chance or 0)))
    cursor.execute('INSERT INTO prediction_tier_history (prediction_id, changed_at, from_tier, '
                   'to_tier, from_chance, to_chance) VALUES (?, ?, ?, ?, ?, ?)',
                   (prediction_id, changed_at, old[0], new_tier, old[1], new_chance))
    cursor.execute('UPDATE predictions SET risk_level = ?, formation_chance = ?, probability = ?, '
                   'pre_demotion_risk = NULL WHERE id = ?',
                   (new_tier, new_chance, new_chance / 100.0, prediction_id))
    return True


def load(conn, prediction_ids=None):
    """{prediction_id: [(changed_at, from_tier, to_tier, from_chance, to_chance), ...]} oldest first."""
    sql = ('SELECT prediction_id, changed_at, from_tier, to_tier, from_chance, to_chance '
           'FROM prediction_tier_history')
    args = ()
    if prediction_ids is not None:
        args = tuple(prediction_ids)
        if not args:
            return {}
        sql += f" WHERE prediction_id IN ({','.join('?' * len(args))})"
    out = {}
    for r in conn.execute(sql + ' ORDER BY changed_at, id', args).fetchall():
        out.setdefault(r[0], []).append(tuple(r)[1:])
    return out


def state_at(changes, when, tier, chance=None):
    """(tier, chance) a prediction carried at `when` (aware datetime).

    `tier` and `chance` are the row's current values, used when it was never raised
    or when every increase had already happened.
    """
    from datetime import datetime
    for changed_at, from_tier, _to, from_chance, _tc in changes or ():
        if datetime.fromisoformat(changed_at) > when:
            return from_tier, from_chance
    return tier, chance
