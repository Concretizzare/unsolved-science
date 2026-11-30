"""Exact regression checks for the ARXP-30034 / Open Problem 2.4 scope audit."""

from fractions import Fraction
from math import gcd
import signal


def rank(rows):
    matrix = [list(map(Fraction, row)) for row in rows]
    pivot_row = 0
    for col in range(len(matrix[0])):
        pivot = next((i for i in range(pivot_row, len(matrix)) if matrix[i][col]), None)
        if pivot is None:
            continue
        matrix[pivot_row], matrix[pivot] = matrix[pivot], matrix[pivot_row]
        for i in range(pivot_row + 1, len(matrix)):
            multiplier = matrix[i][col] / matrix[pivot_row][col]
            matrix[i] = [a - multiplier*b for a, b in zip(matrix[i], matrix[pivot_row])]
        pivot_row += 1
    return pivot_row


def check_relation(roots, relation, positive):
    equations = [tuple(1 for _ in roots), *zip(*roots)]
    assert all(sum(a*b for a, b in zip(row, relation)) == 0 for row in equations)
    parity_sum = sum(relation[1::2])
    if positive:
        # A primitive integer vector spanning the rational line generates the full lattice.
        assert rank(equations) == len(relation) - 1 and gcd(*relation) == 1
        assert parity_sum % 2 == 0
    else:
        assert parity_sum % 2 == 1
    return parity_sum


def fidelity_lower_bound(n, time):
    """Use exact path walk counts and a scalar majorant of the Taylor tail."""
    operator_bound = 2 * time
    error = Fraction(1, 2**18)
    degree = -1
    first_omitted = Fraction(1)
    while degree + 2 < 2 * operator_bound or 2 * first_omitted > error:
        degree += 1
        first_omitted *= Fraction(operator_bound, degree + 1)

    counts = [1] + [0] * (n - 1)
    coefficient = Fraction(1)
    real, imag = Fraction(0), Fraction(0)
    for power in range(degree + 1):
        term = coefficient * counts[-1]
        if power % 4 >= 2:
            term = -term
        if power % 2:
            imag += term
        else:
            real += term
        counts = [counts[1], *(counts[i-1] + counts[i+1] for i in range(1, n-1)), counts[-2]]
        coefficient *= Fraction(time, power + 1)
    return max(Fraction(0), real**2 + imag**2 - 3 * error)


def main():
    signal.alarm(90)
    # The endpoint support of P_n has minus signs exactly at its even spectral indices.
    # The coordinates below are in the bases (1, sqrt(2)) and (1, sqrt(5)).
    p3 = [(0, 1), (0, 0), (0, -1)]
    p4 = [(Fraction(a, 2), Fraction(b, 2)) for a, b in ((1, 1), (-1, 1), (1, -1), (-1, -1))]
    # For P8, a = 2 cos(pi/9) has irreducible polynomial x^3 - 3x - 1.
    # The coordinates are in the basis (1, a, a^2), by the cosine multiple-angle identities.
    p8 = [(0, 1, 0), (-2, 0, 1), (1, 0, 0), (2, 1, -1),
          (-2, -1, 1), (-1, 0, 0), (2, 0, -1), (0, -1, 0)]
    assert check_relation(p3, (1, -2, 1), positive=True) == -2
    assert check_relation(p4, (1, -1, -1, 1), positive=True) == 0
    assert check_relation(p8, (1, -1, 0, -1, 1, 0, 1, -1), positive=False) == -3

    for n, times in ((3, (2, 7)), (4, (3, 28))):
        for k, time in enumerate(times, 1):
            assert fidelity_lower_bound(n, time) > 1 - Fraction(1, 2**k)
        print(f"P{n}: PGST; exact certificates at times {times}")
    assert fidelity_lower_bound(8, 5) > Fraction(3, 4)
    print("P8: no PGST (odd relation), but the exact bound gives F(5) > 3/4")

    # K3 has projector I - J/3 on the eigenvalue -1.
    projector = [[int(i == j) - Fraction(1, 3) for j in range(3)] for i in range(3)]
    assert any(row[0] + row[1] for row in projector)
    assert any(row[0] - row[1] for row in projector)
    print("K3: no PGST (the plus and minus supports overlap)")


if __name__ == "__main__":
    main()
