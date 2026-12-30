#!/usr/bin/env python3
# Template for cx.sh: exact "does this part decide?" counters for hand-picked conditions.
#   sf_tf(id, condition) counts false / true and returns the condition.
#   Put it where the question is "would the decision differ?", not just "is this true?".
# Copy it, keep the top part, and keep or replace the patches. Constants and code are from master at
# 358d1948 (Dec 2026). Each anchor must be found exactly once, so a line that changed upstream fails
# loudly: fix that patch or drop it.
import sys

SRC = sys.argv[1]


def patch(path, old, new):
    p = f"{SRC}/{path}"
    s = open(p).read()
    n = s.count(old)
    assert n == 1, f"{path}: anchor found {n} times: {old[:70]!r}"
    open(p, "w").write(s.replace(old, new))


HELPER = r'''
#include <cstdio>
namespace Stockfish {
inline long sfc[256][2];
inline bool sf_tf(int id, bool c) { ++sfc[id][c]; return c; }
struct SfcPrinter {
    ~SfcPrinter() {
        for (int i = 0; i < 256; ++i)
            if (sfc[i][0] || sfc[i][1]) std::fprintf(stderr, "SFC %d %ld %ld\n", i, sfc[i][0], sfc[i][1]);
    }
};
inline SfcPrinter sfcPrinter;
}
'''
t = open(f"{SRC}/misc.h").read()
k = t.rindex("#endif")
open(f"{SRC}/misc.h", "w").write(t[:k] + HELPER + t[k:])

# 1: parent node futility: a prune blocked only by lmrDepth < 12
patch("search.cpp",
"""                if (!ss->inCheck && lmrDepth < 12 && futilityValue <= alpha)
                {""",
"""                if (!ss->inCheck && futilityValue <= alpha)
                    sf_tf(1, lmrDepth >= 12);
                if (!ss->inCheck && lmrDepth < 12 && futilityValue <= alpha)
                {""")
# 2: capture futility: a prune blocked only by lmrDepth < 8
patch("search.cpp",
"""                if (!givesCheck && lmrDepth < 8)
                {
                    Value futilityValue = ss->staticEval + 234 + 238 * lmrDepth
                                        + PieceValue[capturedPiece] + 117 * captHist / 1024;
""",
"""                if (!givesCheck)
                {
                    Value fv2 = ss->staticEval + 234 + 238 * lmrDepth
                              + PieceValue[capturedPiece] + 117 * captHist / 1024;
                    if (fv2 <= alpha)
                        sf_tf(2, lmrDepth >= 8);
                }
                if (!givesCheck && lmrDepth < 8)
                {
                    Value futilityValue = ss->staticEval + 234 + 238 * lmrDepth
                                        + PieceValue[capturedPiece] + 117 * captHist / 1024;
""")
# 3, 4: hindsight depth++ / depth--
patch("search.cpp",
"""    if (priorReduction >= 3 && !opponentWorsening)
        depth++;
    if (priorReduction >= 2 && depth >= 2 && staticEvalDiff > 166)
        depth--;""",
"""    if (sf_tf(3, priorReduction >= 3 && !opponentWorsening))
        depth++;
    if (sf_tf(4, priorReduction >= 2 && depth >= 2 && staticEvalDiff > 166))
        depth--;""")
# 5: "improving |= staticEval >= beta" changes improving
patch("search.cpp",
"""    improving |= ss->staticEval >= beta;""",
"""    sf_tf(5, !improving && ss->staticEval >= beta);
    improving |= ss->staticEval >= beta;""")
# 6: internal iterative reduction, 7: depth-- after a near-miss null move
patch("search.cpp",
"""    if (!allNode && depth >= 6 && !ttData.move)
        depth--;""",
"""    if (sf_tf(6, !allNode && depth >= 6 && !ttData.move))
        depth--;""")
patch("search.cpp",
"""        else if (nullValue >= beta - 57 && depth >= 2)
            depth--;""",
"""        else if (sf_tf(7, nullValue >= beta - 57 && depth >= 2))
            depth--;""")
# 8: small ProbCut returns
patch("search.cpp",
"""        && !is_decisive(beta) && is_valid(ttData.value) && !is_decisive(ttData.value) && !seekMate)
        return probCutBeta;""",
"""        && !is_decisive(beta) && is_valid(ttData.value) && !is_decisive(ttData.value) && !seekMate)
    {
        sf_tf(8, true);
        return probCutBeta;
    }""")
# 9: the stalemate guard of the SEE pruning saves the move
patch("search.cpp",
"""                if ((alpha >= VALUE_DRAW || pos.non_pawn_material(us) != PieceValue[movedPiece])
                    && !pos.see_ge(move, -margin))
                    continue;""",
"""                if (!pos.see_ge(move, -margin))
                    sf_tf(9, !(alpha >= VALUE_DRAW
                               || pos.non_pawn_material(us) != PieceValue[movedPiece]));
                if ((alpha >= VALUE_DRAW || pos.non_pawn_material(us) != PieceValue[movedPiece])
                    && !pos.see_ge(move, -margin))
                    continue;""")
# 10: false = quiet move at a PV node on the old PV, exempt from the pruning below
patch("search.cpp",
"""            else if (!ss->followPV || !PvNode)
            {""",
"""            else if (sf_tf(10, !ss->followPV || !PvNode))
            {""")
# 11: quiet futility raises bestValue
patch("search.cpp",
"""                    if (bestValue <= futilityValue && !is_win(futilityValue))
                        bestValue = futilityValue;""",
"""                    sf_tf(11, bestValue < futilityValue);
                    if (bestValue <= futilityValue && !is_win(futilityValue))
                        bestValue = futilityValue;""")
# 12: singular extension blocked only by the ttPv part of the depth limit
patch("search.cpp",
"""        if (!rootNode && move == ttData.move && !excludedMove && depth >= 6 + ss->ttPv
            && is_valid(ttData.value) && !is_decisive(ttData.value) && (ttData.bound & BOUND_LOWER)
            && ttData.depth >= depth - 3 && !is_shuffling(move, ss, pos) && !seekMate)
        {""",
"""        if (!rootNode && move == ttData.move && !excludedMove && depth >= 6
            && is_valid(ttData.value) && !is_decisive(ttData.value) && (ttData.bound & BOUND_LOWER)
            && ttData.depth >= depth - 3 && !is_shuffling(move, ss, pos) && !seekMate)
            sf_tf(12, depth == 6 && ss->ttPv);
        if (!rootNode && move == ttData.move && !excludedMove && depth >= 6 + ss->ttPv
            && is_valid(ttData.value) && !is_decisive(ttData.value) && (ttData.bound & BOUND_LOWER)
            && ttData.depth >= depth - 3 && !is_shuffling(move, ss, pos) && !seekMate)
        {""")
# 13-16: singular margins: the ply, correction, ttMoveHistory and ttPv terms change the extension
# 17, 18: extension is 1 / 3
patch("search.cpp",
"""                extension =
                  1 + (value < singularBeta - doubleMargin) + (value < singularBeta - tripleMargin);
""",
"""                extension =
                  1 + (value < singularBeta - doubleMargin) + (value < singularBeta - tripleMargin);
                {
                    auto ext = [&](int dm, int tm) {
                        return 1 + (value < singularBeta - dm) + (value < singularBeta - tm);
                    };
                    const int ply37 = (ss->ply > rootDepth) * 37, ply42 = (ss->ply > rootDepth) * 42;
                    sf_tf(13, ext(doubleMargin + ply37, tripleMargin + ply42) != extension);
                    sf_tf(14, ext(doubleMargin + corrValAdj, tripleMargin + corrValAdj) != extension);
                    sf_tf(15, ext(doubleMargin + 383 * ttMoveHistory / 32768, tripleMargin) != extension);
                    sf_tf(16, ext(doubleMargin, tripleMargin - 79 * ss->ttPv) != extension);
                    sf_tf(17, extension == 1);
                    sf_tf(18, extension == 3);
                }
""")
# 19: negative extension only because ttValue >= beta (not a cut node), 20: no extension at all
patch("search.cpp",
"""            else if (ttData.value >= beta || cutNode)
                extension = -3;""",
"""            else if (sf_tf(19, ttData.value >= beta && !cutNode) || cutNode)
                extension = -3;
            else
                sf_tf(20, true);""")
# 21: the ply limit on LMR extensions decides, 22: LMR wants to extend
patch("search.cpp",
"""            Depth d =
              std::max(1, newDepth + std::min(-r / 1024, ss->ply < 2 * rootDepth ? 2 : 0)) + PvNode;
""",
"""            Depth d =
              std::max(1, newDepth + std::min(-r / 1024, ss->ply < 2 * rootDepth ? 2 : 0)) + PvNode;
            sf_tf(21, std::max(1, newDepth + std::min(-r / 1024, 2)) + PvNode != d);
            sf_tf(22, -r / 1024 > 0);
""")
# 23, 24: deeper / shallower re-search, 25: re-search skipped, 26: "d < newDepth" blocks a deeper one
patch("search.cpp",
"""                newDepth += doDeeperSearch - doShallowerSearch;

                if (newDepth > d)""",
"""                sf_tf(26, d >= newDepth && value > bestValue + 58);
                newDepth += doDeeperSearch - doShallowerSearch;
                sf_tf(23, doDeeperSearch);
                sf_tf(24, doShallowerSearch);
                sf_tf(25, newDepth <= d);

                if (newDepth > d)""")
# 27-29: step 19 depth cuts, where they can matter: first, second, second blocked by newDepth > 2
patch("search.cpp",
"""            // If expected reduction is high, we reduce search depth here
            value = -search<NonPV>(pos, ss + 1, -(alpha + 1), -alpha,""",
"""            // If expected reduction is high, we reduce search depth here
            if (newDepth >= 1)
            {
                sf_tf(27, r > 5114);
                sf_tf(28, r > 5309 && newDepth > 2);
                sf_tf(29, r > 5309 && newDepth == 2);
            }
            value = -search<NonPV>(pos, ss + 1, -(alpha + 1), -alpha,""")
# 30: cutoffCnt counts only because of PvNode, 31: extension >= 2 blocks the count
patch("search.cpp",
"""                    ss->cutoffCnt += (extension < 2) || PvNode;""",
"""                    sf_tf(30, extension >= 2 && PvNode);
                    sf_tf(31, extension >= 2 && !PvNode);
                    ss->cutoffCnt += (extension < 2) || PvNode;""")
# 32: depth -= 3 after an alpha raise, 33: blocked only by depth < 12
patch("search.cpp",
"""                    if (depth > 3 && depth < 12 && !is_decisive(value))
                        depth -= 3;""",
"""                    sf_tf(33, depth >= 12 && !is_decisive(value));
                    if (sf_tf(32, depth > 3 && depth < 12 && !is_decisive(value)))
                        depth -= 3;""")
# 34: ttPv inherited from the parent on a fail low
patch("search.cpp",
"""    if (bestValue <= alpha)
        ss->ttPv = ss->ttPv || (ss - 1)->ttPv;""",
"""    if (bestValue <= alpha)
        sf_tf(34, !ss->ttPv && (ss - 1)->ttPv);
    if (bestValue <= alpha)
        ss->ttPv = ss->ttPv || (ss - 1)->ttPv;""")
# 35: qsearch: a recapture that one of the three pruning rules would have cut
patch("search.cpp",
"""            if (!givesCheck && move.to_sq() != prevSq && !is_loss(futilityBase))
            {""",
"""            if (!givesCheck && move.to_sq() == prevSq && !is_loss(futilityBase))
            {
                Value fv = futilityBase + PieceValue[pos.piece_on(move.to_sq())];
                sf_tf(35, moveCount > 2 || fv <= alpha || !pos.see_ge(move, alpha - futilityBase));
            }
            if (!givesCheck && move.to_sq() != prevSq && !is_loss(futilityBase))
            {""")
# 36: qsearch stand pat stores the eval in the TT
patch("search.cpp",
"""            if (!ss->ttHit)
                ttWriter.write(posKey, VALUE_NONE, false, BOUND_NONE, DEPTH_UNSEARCHED,""",
"""            if (sf_tf(36, !ss->ttHit))
                ttWriter.write(posKey, VALUE_NONE, false, BOUND_NONE, DEPTH_UNSEARCHED,""")
# 37: TT cutoff the bound allows, blocked by node type and depth
patch("search.cpp",
"""        if ((ttData.bound & (ttData.value >= beta ? BOUND_LOWER : BOUND_UPPER))
            && (cutNode == (ttData.value >= beta) || depth > 4))
        {""",
"""        if (ttData.bound & (ttData.value >= beta ? BOUND_LOWER : BOUND_UPPER))
            sf_tf(37, !(cutNode == (ttData.value >= beta) || depth > 4));
        if ((ttData.bound & (ttData.value >= beta ? BOUND_LOWER : BOUND_UPPER))
            && (cutNode == (ttData.value >= beta) || depth > 4))
        {""")
# 38: TT entry deep enough only because of "- (ttData.value <= beta)"
patch("search.cpp",
"""    if (!PvNode && !excludedMove && is_valid(ttData.value)
        && ttData.depth > depth - (ttData.value <= beta))
    {""",
"""    if (!PvNode && !excludedMove && is_valid(ttData.value))
        sf_tf(38, ttData.depth == depth && ttData.value <= beta);
    if (!PvNode && !excludedMove && is_valid(ttData.value)
        && ttData.depth > depth - (ttData.value <= beta))
    {""")
# 39: a useless TT entry gets its depth cut
patch("search.cpp",
"""            ttWriter.penalize(1);""",
"""            sf_tf(39, true);
            ttWriter.penalize(1);""")
# 40: pawn history update from the eval difference, blocked by a TT hit
patch("search.cpp",
"""        if (!ttHit && type_of(pos.piece_on(prevSq)) != PAWN
            && (ss - 1)->currentMove.type_of() != PROMOTION)""",
"""        if (type_of(pos.piece_on(prevSq)) != PAWN
            && (ss - 1)->currentMove.type_of() != PROMOTION)
            sf_tf(40, ttHit);
        if (!ttHit && type_of(pos.piece_on(prevSq)) != PAWN
            && (ss - 1)->currentMove.type_of() != PROMOTION)""")
