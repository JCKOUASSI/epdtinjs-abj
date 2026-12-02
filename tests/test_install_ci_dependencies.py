"""Le diagnostic pip doit préserver l'échec sans publier le journal dans l'annotation."""

import os
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    ("message", "code", "diagnostic"),
    [
        ("Installation fictive terminée", 0, None),
        ("ERROR: ResolutionImpossible", 3, "Conflit de résolution"),
        ("ERROR: No matching distribution found", 1, "Aucune distribution compatible"),
        ("SSLError: CERTIFICATE_VERIFY_FAILED", 2, "Erreur TLS"),
        ("Temporary failure in name resolution", 4, "Échec réseau"),
        ("Erreur inconnue mot-de-passe-fictif", 7, "Cause non classée"),
    ],
)
def test_install_ci_preserve_statut_et_annote_sans_journal(tmp_path, message, code, diagnostic):
    faux_python = tmp_path / "python"
    faux_python.write_text(
        "#!/bin/sh\n"
        'if [ "$*" != "-m pip install -r requirements.txt" ]; then exit 99; fi\n'
        'printf "%s\\n" "$FAUX_MESSAGE"\n'
        'exit "$FAUX_CODE"\n'
    )
    faux_python.chmod(0o755)
    script = Path(__file__).resolve().parents[1] / "scripts" / "install_ci_dependencies.sh"
    env = {
        "PATH": str(tmp_path) + os.pathsep + os.defpath,
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "FAUX_MESSAGE": message,
        "FAUX_CODE": str(code),
    }

    resultat = subprocess.run(["bash", str(script)], cwd=script.parent.parent, env=env, capture_output=True, text=True)

    assert resultat.returncode == code
    annotations = [ligne for ligne in resultat.stdout.splitlines() if ligne.startswith("::error")]
    if diagnostic is None:
        assert annotations == []
    else:
        assert len(annotations) == 1 and diagnostic in annotations[0]
        assert "mot-de-passe-fictif" not in annotations[0]
    assert not list(tmp_path.glob("syget-ci-pip.*"))
