"""Independent comparable-pair definition for small correctness fixtures."""


def reference_concordance(events, times, scores, tied_tol=1e-8):
    correct = discordant = tied = time_tied = 0
    for i in range(len(events)):
        if not events[i]:
            continue
        for j in range(len(events)):
            if times[j] > times[i] or (times[j] == times[i] and not events[j]):
                time_tied += int(times[j] == times[i])
                if abs(scores[i] - scores[j]) <= tied_tol:
                    tied += 1
                elif scores[i] > scores[j]:
                    correct += 1
                else:
                    discordant += 1
    comparable = correct + discordant + tied
    if not comparable:
        raise ValueError("No comparable pairs")
    return (correct + 0.5 * tied) / comparable, correct, discordant, tied, time_tied
