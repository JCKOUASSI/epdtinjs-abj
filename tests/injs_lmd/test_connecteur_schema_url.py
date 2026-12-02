"""Le client INJS-LMD ne doit appeler que des URL http(s).

`urllib.request.urlopen` accepte aussi `file:` et d'autres schémas : une base d'URL mal
configurée deviendrait une lecture de fichier local. Le schéma est donc filtré avant l'appel.
"""

from __future__ import annotations


import pytest

from apps.injs_lmd.services.injs_connector import INJSLMDConnectorClient, ReconciliationINJSError


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://exemple.injs/x", "/chemin/relatif", "data:text/plain,x"])
def test_schemas_non_http_refuses(url):
    client = INJSLMDConnectorClient(base_url="https://injs.example")
    with pytest.raises(ReconciliationINJSError, match="Schéma d'URL refusé"):
        client._default_fetch(url, {})


@pytest.mark.parametrize("url", ["http://injs.example/api", "https://injs.example/api"])
def test_schemas_http_acceptes_par_le_filtre(url, monkeypatch):
    appels: list[str] = []

    class ReponseFactice:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b"{}"

    def urlopen_factice(req, timeout=None):
        appels.append(req.full_url)
        return ReponseFactice()

    monkeypatch.setattr("apps.injs_lmd.services.injs_connector.urllib.request.urlopen", urlopen_factice)
    client = INJSLMDConnectorClient(base_url="https://injs.example")
    assert client._default_fetch(url, {}) == {}
    assert appels == [url]
