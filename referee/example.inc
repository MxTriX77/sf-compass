//K 8 rules with a known Fishtest result, see example-switches.py
//P 1 uniform +128
                case 1 :
                    r += 128;
                    break;
//P 2 uniform -128
                case 2 :
                    r -= 128;
                    break;
//P 3 OFF near-miss null move (passed STC+LTC)
//P 4 OFF razoring at all nodes only (STC+LTC)
//P 5 OFF alpha-eval in LMR (passed STC+LTC)
//P 6 ON late-move limit halved at cut (-2.0)
//P 7 ON less reduction after a reduction (-0.1)
//P 8 ON cut nodes, prior reduction (STC+, LTC-)
                case 8 :
                    if (cutNode)
                        r += (priorReduction > 0) * 1000 - 500;
                    break;
//CHILD
    if (priorReduction >= 3 && !opponentWorsening)
        depth++;
    if (priorReduction >= 2 && depth >= 2 && staticEvalDiff > 166)
        depth--;
