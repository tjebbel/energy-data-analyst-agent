from analyst.numbers import unverified_numbers

EVIDENCE = [
    "zone,year,solar_capture_rate,battery_revenue_eur_per_mw,negative_price_hours\n"
    "NL,2019,0.940123,8707.2,3\nNL,2025,0.617341,61041.4,584"
]


def test_rounded_and_scaled_numbers_are_found():
    text = "Capture fell from 0.94 (2019) to 0.62 in 2025, with 584 negative hours and EUR 61k per MW."
    assert unverified_numbers(text, EVIDENCE) == []


def test_percent_of_a_fraction_is_found():
    assert unverified_numbers("Solar earned 62% of the average price.", EVIDENCE) == []


def test_invented_and_mental_math_numbers_are_flagged():
    text = "That is a 34.3% fall and battery revenue of EUR 75,000."
    assert unverified_numbers(text, EVIDENCE) == ["34.3%", "75,000"]


def test_years_small_counts_dates_and_list_markers_are_ignored():
    text = "1. Top 5 zones in 2025\n2. Data to 2026-11-15, see r2 and chart c1."
    assert unverified_numbers(text, EVIDENCE) == []


def test_numbers_from_the_question_count_as_evidence():
    assert unverified_numbers("Above EUR 150 per MW", EVIDENCE + ["more than 150 per MW?"]) == []
