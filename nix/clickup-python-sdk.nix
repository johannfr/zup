{
  buildPythonPackage,
  fetchPypi,
  certifi,
  charset-normalizer,
  idna,
  requests,
  urllib3,
}:
# Upstream's Git checkout declares 1.0.0; use the published wheel instead.
buildPythonPackage (finalAttrs: {
  pname = "clickup-python-sdk";
  version = "2.0.1";
  format = "wheel";

  src = fetchPypi {
    pname = "clickup_python_sdk";
    inherit (finalAttrs) version;
    format = "wheel";
    python = "py3";
    dist = "py3";
    hash = "sha256-paJT2oQ5sTAWe5ZlSOlmb7I1H420OG+/npqleHF36/8=";
  };

  dependencies = [certifi charset-normalizer idna requests urllib3];
  pythonImportsCheck = ["clickup_python_sdk.api"];
})
