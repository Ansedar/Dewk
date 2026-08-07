"""
dewkOllama.py – Local LLM integration for Dewk (Fluke DewK 1620 environmental monitor).

This module is a drop-in replacement for the manual copy/paste AI round-trip in
dewkCauses.py.  Instead of copying the prompt to a browser-based chat interface,
it fires the same payload directly at a locally-running Ollama server and returns
the raw JSON text that dewkCauses.parse_ai_response() (or the newer
parse_ai_analysis()) already knows how to handle.

With the schema-3 payload (dewk-cause-request/3), the AI is asked to do two
things in a single call: detect temporal patterns in the event_timeline, and
attribute a cause to each event group.  parse_ai_analysis() splits that
combined response into (patterns, causes).

Quick-start requirements
------------------------
1. Install and start Ollama:   ollama serve
2. Pull at least one model:    ollama pull llama3.1
3. Pass the dict produced by   dewkCauses.to_ai_payload()[0]  to ask_ollama().
   Feed the returned string to dewkCauses.parse_ai_analysis() for the combined
   patterns+causes response, or dewkCauses.parse_ai_response() for causes only.

Key design decisions
--------------------
* Pure stdlib – only urllib is used for HTTP; no third-party "requests" needed.
* format="json" in the Ollama request body activates the sampler-level JSON
  constraint, so the model cannot emit markdown fences, preamble text, or any
  non-JSON content.  This removes a whole class of parse failures.
* temperature=0.3 keeps cause attribution deterministic and factual.
* The three pure functions (check_ollama, list_models, ask_ollama) have no Qt
  dependency and can be used from scripts, tests, or a CLI.
* OllamaWorker is a QThread subclass that wraps ask_ollama for use in the Qt
  UI.  Its import is guarded so the module still imports cleanly in non-GUI
  contexts (e.g. unit tests, headless data-processing scripts).  If neither
  PySide6 nor PyQt6 is installed, OllamaWorker is set to None.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------

DEFAULT_HOST: str = "http://localhost:11434"
DEFAULT_MODEL: str = "llama3.1"
DEFAULT_TIMEOUT: int = 120  # seconds – generous for slow/quantised models

# JSON Schema that constrains Ollama's output to exactly {patterns, groups}.
# Passed via the "format" key in the API request — Ollama enforces this at the
# sampler level, so the model literally cannot emit anything outside this shape.
RESPONSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "patterns": {
    "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "instrument": {"type": "string"},
                    "event_type": {"type": "string"},
                    "periodicity": {"type": "string"},
                    "description": {"type": "string"},
                    "confidence": {"type": "number"},
                    "event_count": {"type": "integer"},
                },
                "required": ["description", "confidence"],
            },
        },
        "groups": {
            "type": "object",
            "additionalProperties": {"type": "string"},
        },
    },
    "required": ["patterns", "groups"],
}


# ---------------------------------------------------------------------------
# Pure HTTP helpers (no Qt dependency)
# ---------------------------------------------------------------------------

def check_ollama(
    host: str = DEFAULT_HOST,
    timeout: int = 3,
) -> bool:
    """Return True if an Ollama server is reachable at *host*, False otherwise.

    Performs a lightweight GET /api/tags and checks for HTTP 200.  Any network
    error, timeout, or unexpected status code is silently caught and returns
    False so callers can use this as a simple boolean guard.
    """
    try:
        url = f"{host.rstrip('/')}/api/tags"
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def list_models(
    host: str = DEFAULT_HOST,
    timeout: int = 5,
) -> list[str]:
    """Return a list of model name strings available on the Ollama server.

    Parses the ``models`` array from GET /api/tags.  Returns an empty list on
    any failure (connection refused, timeout, malformed JSON, etc.) so callers
    can populate a combo-box without crashing when Ollama is not running.
    """
    try:
        url = f"{host.rstrip('/')}/api/tags"
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return []
            data: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
        models = data.get("models", [])
        return [m["name"] for m in models if isinstance(m, dict) and "name" in m]
    except Exception:
        return []


def ask_ollama(
    payload: dict[str, Any],
    model: str = DEFAULT_MODEL,
    host: str = DEFAULT_HOST,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """Send *payload* to Ollama and return the model's raw JSON response string.

    Parameters
    ----------
    payload:
        The dict produced by ``dewkCauses.to_ai_payload()[0]``.  Expected keys:

        * ``"instructions"`` – task instructions telling the model what to
          do with the data (pattern detection + cause attribution).
        * ``"context"`` – dict of ambient/instrument metadata.
        * ``"detected_patterns"`` – list of pattern dicts extracted from the
          out-of-tolerance event log by the local statistical detector.
        * ``"event_timeline"`` – per-instrument chronological list of
          individual events, so the AI can detect temporal patterns the
          local detector may miss (schema 3+).
        * ``"groups"`` – list of grouped event dicts for multi-channel analysis.

    The instructions and data are combined into a single user message that
    explicitly tells the model to ACT on the data (not describe it), framed
    with ``=== EVENT DATA TO ANALYZE ===`` markers so the model clearly
    distinguishes instructions from data.  The system message is a short,
    forceful "you are a JSON-only API" directive.  Output is constrained by
    ``RESPONSE_SCHEMA`` (a JSON Schema, not just ``"json"``) so the model
    can only produce ``{patterns: [...], groups: {...}}``.

    model:
        Ollama model tag, e.g. ``"llama3.1"``, ``"mistral"``,
        ``"phi3:mini"``.

    host:
        Base URL of the Ollama server (no trailing slash).

    timeout:
        Socket timeout in seconds.  Increase for very large models or slow
        hardware.

    Returns
    -------
    str
        The ``message.content`` string from Ollama's response.  Because
    ``format`` is set to a JSON Schema (not just "json"), this is
    guaranteed to match the exact {patterns, groups} structure with no
    surrounding markdown or prose.

    Raises
    ------
    ConnectionError
        If the HTTP request fails at the network level (server not running,
        wrong host/port, timeout, etc.) or Ollama returns an HTTP error
        (e.g. 404 model not found).
    RuntimeError
        If the HTTP response cannot be decoded as JSON, or if
        ``message.content`` is absent or empty.
    """
    # ---- build the prompt ---------------------------------------------------
    # The key fix: instructions go in the USER message, not just system.
    # Small models (8B) weight user messages far more heavily than system
    # messages.  We also frame the data explicitly so the model treats it as
    # input to act on, not as something to describe.
    instructions = payload.get("instructions", "")
    data_block = json.dumps(
        {
            "context": payload.get("context", {}),
            "detected_patterns": payload.get("detected_patterns", []),
            "event_timeline": payload.get("event_timeline", []),
            "groups": payload.get("groups", []),
        },
        indent=2,
        ensure_ascii=False,
    )

    user_message = (
        f"{instructions}\n\n"
        f"=== EVENT DATA TO ANALYZE ===\n"
        f"{data_block}\n"
        f"=== END EVENT DATA ===\n\n"
        f"Analyze the event data above. Do NOT describe the data — ACT on it.\n"
        f"1. Detect temporal patterns in the event_timeline.\n"
        f"2. Assign a real-world cause to each group in the groups array.\n\n"
        f"Respond with ONLY a JSON object with exactly two keys:\n"
        f'  "patterns": array of {{instrument, event_type, periodicity, '
        f"description, confidence (0-1), event_count}}\n"
        f'  "groups": object mapping each group id (g1, g2, ...) to a cause '
        f"string (max 120 chars)\n"
        f"Output the JSON object directly. No prose. No markdown fences. "
        f"No explanation. Only the JSON."
    )

    request_body = json.dumps(
        {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a JSON-only analysis API for environmental "
                        "monitoring data. You receive event data and respond "
                        "with a structured JSON analysis. You never output "
                        "prose, markdown, or descriptions of the data. You "
                        "only output the JSON result object."
                    ),
                },
                {
                    "role": "user",
                    "content": user_message,
                },
            ],
            "format": RESPONSE_SCHEMA,  # schema-constrained output
            "stream": False,
            "options": {
                "temperature": 0.3,  # low temp = deterministic cause attribution
            },
        },
        ensure_ascii=False,
    ).encode("utf-8")

    url = f"{host.rstrip('/')}/api/chat"
    req = urllib.request.Request(
        url,
        data=request_body,
        method="POST",
        headers={"Content-Type": "application/json"},
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        # Ollama is reachable but returned an HTTP error (404 model not found,
        # 500 internal error, etc.).  HTTPError is a subclass of URLError so
        # it must be caught first.
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        # Try to extract Ollama's error message from the JSON body.
        err_detail = body
        try:
            err_json = json.loads(body)
            err_detail = err_json.get("error", body)
        except (json.JSONDecodeError, AttributeError):
            pass
        if exc.code == 404:
            raise ConnectionError(
                f"Ollama does not have model {model!r}.  "
                f"Pull it first with:  ollama pull {model}\n"
                f"Details: {err_detail}"
            ) from exc
        raise ConnectionError(
            f"Ollama at {host!r} returned HTTP {exc.code}: {err_detail}"
        ) from exc
    except urllib.error.URLError as exc:
        raise ConnectionError(
            f"Could not reach Ollama at {host!r}.  "
            f"Make sure 'ollama serve' is running and the host/port are correct.  "
            f"Underlying error: {exc}"
        ) from exc

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Ollama returned a response that is not valid JSON.  "
            f"Raw response (first 500 chars): {raw[:500]!r}"
        ) from exc

    try:
        content: str = data["message"]["content"]
    except (KeyError, TypeError) as exc:
        raise RuntimeError(
            f"Unexpected Ollama response structure – 'message.content' not found.  "
            f"Keys present: {list(data.keys()) if isinstance(data, dict) else 'N/A'}"
        ) from exc

    if not content:
        raise RuntimeError(
            "Ollama returned an empty 'message.content'.  "
            "The model may have refused the request or been interrupted."
        )

    return content


# ---------------------------------------------------------------------------
# Optional Qt worker (guarded import – safe in non-GUI contexts)
# ---------------------------------------------------------------------------

try:
    from PySide6.QtCore import QThread, Signal as _Signal  # type: ignore[import]
    _QT_AVAILABLE = True
    _SIGNAL_CLASS = _Signal
except ImportError:
    try:
        from PyQt6.QtCore import QThread, pyqtSignal as _Signal  # type: ignore[import]
        _QT_AVAILABLE = True
        _SIGNAL_CLASS = _Signal
    except ImportError:
        _QT_AVAILABLE = False


if _QT_AVAILABLE:
    class OllamaWorker(QThread):  # type: ignore[misc]
        """QThread wrapper around :func:`ask_ollama` for non-blocking UI integration.

        Emit :pyqt:`finished(str)` with the raw JSON text on success, or
        :pyqt:`error(str)` with a human-readable message on any failure.

        Typical usage in a PySide6/PyQt6 widget::

            self._worker = OllamaWorker(payload, model=self.model_combo.currentText())
            self._worker.finished.connect(self._on_ai_response)
            self._worker.error.connect(self._on_ai_error)
            self._worker.start()
        """

        finished: _SIGNAL_CLASS = _SIGNAL_CLASS(str)  # type: ignore[valid-type]
        error: _SIGNAL_CLASS = _SIGNAL_CLASS(str)     # type: ignore[valid-type]

        def __init__(
            self,
            payload: dict[str, Any],
            model: str = DEFAULT_MODEL,
            host: str = DEFAULT_HOST,
            timeout: int = DEFAULT_TIMEOUT,
            parent: object = None,
        ) -> None:
            super().__init__(parent)
            self._payload = payload
            self._model = model
            self._host = host
            self._timeout = timeout

        def run(self) -> None:
            """Entry point called by Qt when the thread starts.

            Calls :func:`ask_ollama` with the stored arguments.  Emits
            ``finished`` on success or ``error`` on any exception.  The error
            string is formatted for direct display in a QMessageBox or status
            bar – it includes the exception type prefix so the user can tell a
            network failure from a parse failure at a glance.
            """
            try:
                result = ask_ollama(
                    self._payload,
                    model=self._model,
                    host=self._host,
                    timeout=self._timeout,
                )
                self.finished.emit(result)
            except ConnectionError as exc:
                self.error.emit(f"Connection error: {exc}")
            except RuntimeError as exc:
                self.error.emit(f"Response error: {exc}")
            except Exception as exc:  # noqa: BLE001
                self.error.emit(f"Unexpected error ({type(exc).__name__}): {exc}")

else:
    # Non-GUI environment – expose None so import-time checks like
    # ``if OllamaWorker is not None`` work without AttributeError.
    OllamaWorker = None  # type: ignore[assignment,misc]
    AnalysisWorker = None  # type: ignore[assignment,misc]


if _QT_AVAILABLE:
    class AnalysisWorker(QThread):  # type: ignore[misc]
        """QThread that asks Ollama and parses the combined patterns+causes reply.

        Unlike OllamaWorker (which emits raw text), this one calls
        dewkCauses.parse_ai_analysis() internally and emits structured
        signals:

        * ``analysis_finished(list, dict)`` — (patterns, causes) where
          *patterns* is a list of pattern dicts (with ``"source": "ai"``)
          and *causes* is {group_id_or_event_key: cause_string}.
        * ``error(str)`` — human-readable failure message.

        The import of dewkCauses is deferred to run() so that dewkOllama
        can still be imported in environments where dewkCauses is not on
        the path (e.g. isolated unit tests of the HTTP helpers).

        Typical usage::

            self._worker = AnalysisWorker(payload, model="llama3.1")
            self._worker.analysis_finished.connect(self._on_analysis)
            self._worker.error.connect(self._on_analysis_error)
            self._worker.start()
        """

        analysis_finished: _SIGNAL_CLASS = _SIGNAL_CLASS(list, dict)  # type: ignore[valid-type]
        error: _SIGNAL_CLASS = _SIGNAL_CLASS(str)                     # type: ignore[valid-type]

        def __init__(
            self,
            payload: dict[str, Any],
            model: str = DEFAULT_MODEL,
            host: str = DEFAULT_HOST,
            timeout: int = DEFAULT_TIMEOUT,
            parent: object = None,
        ) -> None:
            super().__init__(parent)
            self._payload = payload
            self._model = model
            self._host = host
            self._timeout = timeout

        def run(self) -> None:
            """Call ask_ollama, parse with parse_ai_analysis, emit results."""
            try:
                import dewkCauses  # deferred so HTTP helpers stay standalone
            except ImportError as exc:
                self.error.emit(
                    f"Could not import dewkCauses for response parsing: {exc}")
                return
            try:
                raw_text = ask_ollama(
                    self._payload,
                    model=self._model,
                    host=self._host,
                    timeout=self._timeout,
                )
                patterns, causes = dewkCauses.parse_ai_analysis(raw_text)
                self.analysis_finished.emit(patterns, causes)
            except ConnectionError as exc:
                self.error.emit(f"Connection error: {exc}")
            except RuntimeError as exc:
                self.error.emit(f"Response error: {exc}")
            except ValueError as exc:
                self.error.emit(f"Parse error: {exc}")
            except Exception as exc:  # noqa: BLE001
                self.error.emit(
                    f"Unexpected error ({type(exc).__name__}): {exc}")








