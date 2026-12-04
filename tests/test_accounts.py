import pyotp
from core.accounts import Vault, clean_totp, live_code, new_key, new_password


def test_password_rules():
    for _ in range(200):
        p = new_password()
        assert len(p) == 14 and p.isalnum()
        assert any(c.islower() for c in p) and any(c.isupper() for c in p) and sum(c.isdigit() for c in p) >= 2
        assert not set(p) & set("0O1lI")


def test_vault_round_trip_and_wrong_key():
    v = Vault(new_key())
    t = v.lock("Secret123")
    assert t != "Secret123" and v.unlock(t) == "Secret123"
    assert Vault(new_key()).unlock(t) == ""  # another key cannot read it
    assert not Vault("").ready


def test_clean_totp_forms():
    key = pyotp.random_base32()
    spaced = " ".join(key[i:i + 4] for i in range(0, len(key), 4)).lower()
    assert clean_totp(spaced) == key
    assert clean_totp(f"otpauth://totp/Sony:me@x.org?secret={key}&issuer=Sony") == key
    assert clean_totp("hello") == "" and clean_totp("") == ""


def test_live_code_matches_rfc6238_vector():
    # RFC 6238 test secret "12345678901234567890" at T=59 gives 287082 (6 digits, SHA1)
    key = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
    code, left = live_code(key, now=59)
    assert code == "287082" and left == 1
    assert live_code(key, now=1111111109)[0] == "081804"
