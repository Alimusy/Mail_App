import os, tempfile
from streamlit.testing.v1 import AppTest

def make():
    d = tempfile.mkdtemp()
    os.environ.update(APP_PASSWORD="pw", DATABASE_URL=f"sqlite:///{d}/t.db", MAIL_DOMAIN="moskiventures.org")
    os.environ.pop("IMAP_PASSWORD", None)
    return AppTest.from_file(os.path.join(os.path.dirname(__file__), "..", "app.py"), default_timeout=30)

def test_gate_then_generate_and_browse():
    at = make().run()
    assert not at.exception and at.text_input[0].label == "Password"
    at.text_input[0].set_value("wrong"); at.button[0].click(); at.run()
    assert any("Wrong password" in e.value for e in at.error)
    at.text_input[0].set_value("pw"); at.button[0].click(); at.run()
    assert not at.exception
    # generate tab
    gen_btn = [b for b in at.button if b.label == "Generate addresses"][0]
    gen_btn.click(); at.run()
    assert not at.exception
    assert any("addresses created" in s.value for s in at.success)
    # addresses tab now lists them
    assert len(at.dataframe) == 1 and len(at.dataframe[0].value) == 50
