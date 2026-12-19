import pandas as pd

from analyst.sandbox import run_python


def test_dataframe_result_and_stdout():
    frame = pd.DataFrame({"zone": ["NL", "DE", "NL"], "hours": [584, 450, 10]})
    outcome = run_python(
        "out = results['r1'].groupby('zone')['hours'].sum()\nprint('zones:', out.size)\nresult = out",
        {"r1": frame},
    )
    assert outcome.ok, outcome.error
    assert "zones: 2" in outcome.stdout
    assert outcome.frame.set_index("zone").loc["NL", "hours"] == 594


def test_scalar_result():
    outcome = run_python("result = round(0.62 / 0.94 - 1, 3)")
    assert outcome.ok and outcome.value == "-0.34"


def test_error_is_reported():
    outcome = run_python("print('before')\n1 / 0")
    assert not outcome.ok
    assert "ZeroDivisionError" in outcome.error and "before" in outcome.stdout


def test_timeout():
    outcome = run_python("while True:\n    pass", timeout_s=1)
    assert not outcome.ok and "stopped" in outcome.error


def test_api_keys_are_not_visible(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    outcome = run_python("import os\nprint(os.environ.get('ANTHROPIC_API_KEY'))")
    assert outcome.ok and outcome.stdout.strip() == "None"
