# Tiny Checkers engine. 8x8 English draughts (OpenSpiel rules) vs the house ladder.
# Board: 32 dark squares, i -> rank i>>2, file (i&3)*2 + (rank&1).
# Pieces: 0 empty, 1 black man, 2 black king, 3 white man, 4 white king.
# Side: 0 black (moves first), 1 white. A man crowns on the far rank and the
# move ends there; captures are compulsory; a jump that can go on must go on.
# Search: negamax alpha-beta, iterative deepening to a FIXED node budget
# (never a clock: trials are replayed and must play the same moves),
# transposition table, capture-only quiescence, killer moves, PVS at root.
# Deterministic: no randomness, no wall clock in the search.

import json
import os
import sys
import urllib.error
import urllib.request

ENV_URL = os.environ.get("MAKEFUN_ENV_URL") or sys.exit("MAKEFUN_ENV_URL is not set")

FILES = "abcdefgh"
DIRS = ((1, -1), (1, 1), (-1, -1), (-1, 1))
STEP = [[-1] * 4 for _ in range(32)]
JUMP = [[-1] * 4 for _ in range(32)]
for _sq in range(32):
    _r, _f = _sq >> 2, (_sq & 3) * 2 + ((_sq >> 2) & 1)
    for _d in range(4):
        _r1, _f1 = _r + DIRS[_d][0], _f + DIRS[_d][1]
        if 0 <= _r1 < 8 and 0 <= _f1 < 8:
            STEP[_sq][_d] = _r1 * 4 + (_f1 >> 1)
        _r2, _f2 = _r1 + DIRS[_d][0], _f1 + DIRS[_d][1]
        if 0 <= _r2 < 8 and 0 <= _f2 < 8:
            JUMP[_sq][_d] = _r2 * 4 + (_f2 >> 1)


def sq_name(i):
    r, f = i >> 2, (i & 3) * 2 + ((i >> 2) & 1)
    return FILES[f] + str(r + 1)


def sq_of(name):
    return (int(name[1]) - 1) * 4 + ((ord(name[0]) - 97) >> 1)


def parse_position(position):
    parts = position.split()
    board = [0] * 32
    for i, ch in enumerate(parts[0]):
        board[i] = {".": 0, "b": 1, "B": 2, "w": 3, "W": 4}[ch]
    return board, 0 if parts[1] == "b" else 1


def move_to_str(path):
    return "".join(sq_name(s) for s in path)


def str_to_path(move):
    return tuple(sq_of(move[i:i + 2]) for i in range(0, len(move), 2))


def crowns(piece, sq):
    if piece == 1:
        return sq >= 28
    if piece == 3:
        return sq < 4
    return False


# A move is (path, caps): path = tuple of squares, caps = (square, piece) captured.
def _jump_moves(board, side, sq, path, caps, out):
    piece = board[sq]
    is_king = piece % 2 == 0
    dirs = range(4) if is_king else (range(2) if side == 0 else range(2, 4))
    extended = False
    for d in dirs:
        mid = STEP[sq][d]
        land = JUMP[sq][d]
        if mid < 0 or land < 0 or board[land] != 0:
            continue
        q = board[mid]
        if q == 0 or ((q - 1) >> 1) == side:
            continue
        board[sq] = 0
        board[mid] = 0
        board[land] = piece
        if piece % 2 == 1 and crowns(piece, land):
            out.append((path + (land,), caps + ((mid, q),)))
            extended = True
        else:
            extended = True
            _jump_moves(board, side, land, path + (land,), caps + ((mid, q),), out)
        board[land] = 0
        board[mid] = q
        board[sq] = piece
    if not extended and len(path) > 1:
        out.append((path, caps))


def gen_moves(board, side):
    caps = []
    steps = []
    for i, p in enumerate(board):
        if p == 0 or ((p - 1) >> 1) != side:
            continue
        is_king = p % 2 == 0
        dirs = range(4) if is_king else (range(2) if side == 0 else range(2, 4))
        before = len(caps)
        _jump_moves(board, side, i, (i,), (), caps)
        if len(caps) == before:
            for d in dirs:
                t = STEP[i][d]
                if t >= 0 and board[t] == 0:
                    steps.append(((i, t), ()))
    return caps if caps else steps


def gen_captures(board, side):
    caps = []
    for i, p in enumerate(board):
        if p == 0 or ((p - 1) >> 1) != side:
            continue
        _jump_moves(board, side, i, (i,), (), caps)
    return caps


def has_move(board, side):
    for i, p in enumerate(board):
        if p == 0 or ((p - 1) >> 1) != side:
            continue
        is_king = p % 2 == 0
        dirs = range(4) if is_king else (range(2) if side == 0 else range(2, 4))
        for d in dirs:
            mid = STEP[i][d]
            if mid < 0:
                continue
            if board[mid] == 0:
                return True
            land = JUMP[i][d]
            q = board[mid]
            if land >= 0 and board[land] == 0 and q != 0 and ((q - 1) >> 1) != side:
                return True
    return False


def make_move(board, move):
    path, caps = move
    piece = board[path[0]]
    board[path[0]] = 0
    for sq, _ in caps:
        board[sq] = 0
    landed = 2 if piece == 1 and path[-1] >= 28 else 4 if piece == 3 and path[-1] < 4 else piece
    board[path[-1]] = landed
    return piece


def unmake_move(board, move, piece):
    path, caps = move
    board[path[-1]] = 0
    board[path[0]] = piece
    for sq, q in caps:
        board[sq] = q


# Eval: man 100, king 300; men gain for advancing, centre and back rank;
# kings gain for centre; tempo +4. Score from Black's view, flipped for White.
def evaluate(board, side):
    score = 0
    for i, p in enumerate(board):
        if p == 0:
            continue
        r, f = i >> 2, (i & 3) * 2 + ((i >> 2) & 1)
        centre = 7 - abs(2 * f - 7)
        if p == 1:
            v = 100 + r * 5 + centre + (6 if r == 0 else 0)
        elif p == 3:
            v = 100 + (7 - r) * 5 + centre + (6 if r == 7 else 0)
        else:
            v = 300 + centre * 2
        score += v if p < 3 else -v
    return (score + 4) if side == 0 else -(score + 4)


MATE = 100000
nodes = 0
NODE_BUDGET = 35000
MAX_DEPTH = 12
TT = {}
killers = {}


class Abort(Exception):
    pass


def _check_budget():
    global nodes
    nodes += 1
    if nodes & 1023 == 0 and nodes > NODE_BUDGET:
        raise Abort


def quiesce(board, side, alpha, beta, qd):
    _check_budget()
    caps = gen_captures(board, side)
    if not caps or qd <= 0:
        return evaluate(board, side)
    # captures are compulsory in checkers: no stand-pat, must take one
    best = -MATE
    for move in caps:
        piece = make_move(board, move)
        try:
            val = -quiesce(board, 1 - side, -beta, -alpha, qd - 1)
        finally:
            unmake_move(board, move, piece)
        if val > best:
            best = val
        if best > alpha:
            alpha = best
        if alpha >= beta:
            return beta
    return best


def search(board, side, depth, alpha, beta, ply):
    _check_budget()
    key = (bytes(board), side)
    entry = TT.get(key)
    if entry is not None and entry[0] >= depth:
        _d, _v, _flag, _m = entry
        if _flag == 0:
            return _v
        if _flag == 1 and _v >= beta:
            return _v
        if _flag == 2 and _v <= alpha:
            return _v
    if depth <= 0:
        if not has_move(board, side):
            return -MATE + ply
        return quiesce(board, side, alpha, beta, 8)
    moves = gen_moves(board, side)
    if not moves:
        return -MATE + ply
    tt_move = entry[3] if entry is not None else None
    kill = killers.get((bytes(board), side, ply))

    def order_key(m):
        if m == tt_move:
            return (0, 0)
        if m == kill:
            return (1, 0)
        return (2, -len(m[1]))

    moves.sort(key=order_key)
    best = -MATE
    best_move = None
    orig_alpha = alpha
    for move in moves:
        piece = make_move(board, move)
        try:
            val = -search(board, 1 - side, depth - 1, -beta, -alpha, ply + 1)
        finally:
            unmake_move(board, move, piece)
        if val > best:
            best = val
            best_move = move
        if best > alpha:
            alpha = best
        if alpha >= beta:
            killers[(bytes(board), side, ply)] = move
            break
    # flags: 0 exact, 1 lower-bound (fail high), 2 upper-bound (fail low)
    if best <= orig_alpha:
        flag = 2
    elif best >= beta:
        flag = 1
    else:
        flag = 0
    TT[key] = (depth, best, flag, best_move)
    return best


def choose_move(board, side, legal_strs):
    global nodes
    if len(legal_strs) == 1:
        return legal_strs[0]
    legal = []
    for s in legal_strs:
        path = str_to_path(s)
        caps = []
        for a, b in zip(path, path[1:]):
            if abs((b >> 2) - (a >> 2)) == 2:
                mid_r = ((a >> 2) + (b >> 2)) // 2
                mid_f = (((a & 3) * 2 + ((a >> 2) & 1)) + ((b & 3) * 2 + ((b >> 2) & 1))) // 2
                caps.append((mid_r * 4 + (mid_f >> 1), board[mid_r * 4 + (mid_f >> 1)]))
        legal.append(((path, tuple(caps)), s))
    legal.sort(key=lambda ms: -len(ms[0][1]))
    best_str = legal[0][1]
    nodes = 0
    TT.clear()
    killers.clear()
    for depth in range(2, MAX_DEPTH + 1):
        try:
            best_val = -MATE
            cur_best = None
            for move, s in legal:
                piece = make_move(board, move)
                try:
                    # PVS: narrow window at the root; re-search if it looks better
                    val = -search(board, 1 - side, depth - 1, -MATE, -best_val, 1)
                    if val > best_val:
                        val = -search(board, 1 - side, depth - 1, -MATE, MATE, 1)
                finally:
                    unmake_move(board, move, piece)
                if val > best_val:
                    best_val = val
                    cur_best = s
            best_str = cur_best
        except Abort:
            break
    return best_str


def post(path, body):
    req = urllib.request.Request(
        ENV_URL + path,
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        sys.exit(f"{path}: HTTP {e.code} {e.read().decode(errors='replace')}")


def main():
    while True:
        g = post("/game", {})
        if g["status"] == "done":
            break
        while g["status"] == "your_move":
            board, side = parse_position(g["position"])
            move = choose_move(board, side, g["legal_moves"])
            g = post("/move", {"game": g["game"], "move": move})
        print(f"game {g['game']}: {g['outcome']} by {g['reason']}", file=sys.stderr)
    print(f"done: {g.get('wins')} won, {g.get('draws')} drawn, {g.get('losses')} lost", file=sys.stderr)


if __name__ == "__main__":
    main()
