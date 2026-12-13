"""What Karen is, as plain text for AI agents: /llms.txt.

The Framer site loads Karen's chat with JavaScript, so an agent that reads the raw HTML sees only
"Karen wordt geladen…". This file says what Karen does and how to call her API, without a script.
They only describe endpoints that exist in energy_voice_app.py; tests/test_karen_agent_pages.py checks that.
"""

from __future__ import annotations

SITE_URL = "https://ask-karen.framer.website/"
V_TEST_URL = "https://www.vtest.be/"

# (method, path, what it does): every path here must be a route of the API app.
ENDPOINTS: tuple[tuple[str, str, str], ...] = (
    ("POST", "/api/upload", "Upload an energy bill (PDF, or a JPG/PNG photo; at most 15 MB and 30 pages) as multipart "
     "field `file`. Returns a `session_id`, a short summary and the bill as structured JSON (`invoice`)."),
    ("POST", "/api/answer", "Ask a question as JSON `{\"question\": \"...\"}`. Add `session_id` to ask about an "
     "uploaded bill, and `history` (up to 6 earlier turns) for follow-up questions."),
    ("POST", "/api/contract-check", "Yearly cost of the current contract against today's verified tariff cards, and "
     "the saving. Send the `session_id` of an uploaded bill, or postcode, meter type and yearly usage."),
    ("GET", "/api/contract-options", "The verified electricity and gas products a contract can be matched to."),
    ("GET", "/api/today", "Today's Belgian wholesale electricity price this hour and the next cheap hour."),
)

WHAT_KAREN_DOES = (
    "Reads a Belgian electricity or gas bill and explains it: period, usage, costs, advances paid and what is due.",
    "Compares the contract on the bill with today's verified tariff cards and shows the yearly saving in euro.",
    "Answers questions about Belgian energy (prices, network costs, the capacity tariff, social tariff, switching, "
    "complaints) with links to the sources she used.",
)

PRIVACY = (
    "A bill is read on Karen's own server and kept in memory for at most one hour; it is not stored. When a "
    "language model helps read a bill, it only gets masked passages.",
    "Customer, account, meter and EAN numbers are masked in the passages Karen shows.",
    "Karen does not list or rank every offer: for that she points to the V-test of the Flemish regulator "
    "(BruSim in Brussels, CompaCWaPE in Wallonia).",
)


def llms_txt(base_url: str) -> str:
    """The /llms.txt file (llmstxt.org format): a title, a one-line summary, then sections of links."""
    base = base_url.rstrip("/")
    lines = [
        "# Karen, Belgian energy assistant",
        "",
        "> Karen reads your Belgian energy bill, tells you what you can save per year and answers energy "
        "questions with sources. Dutch first; French and English work too.",
        "",
        "## What Karen does",
        "",
        *(f"- {item}" for item in WHAT_KAREN_DOES),
        "",
        "## API",
        "",
        f"- [OpenAPI schema]({base}/openapi.json): every endpoint with its request and response fields",
        *(f"- `{method} {base}{path}`: {text}" for method, path, text in ENDPOINTS),
        "",
        "## Privacy",
        "",
        *(f"- {item}" for item in PRIVACY),
        "",
        "## Links",
        "",
        f"- [Chat with Karen]({SITE_URL})",
        f"- [V-test, compare all offers]({V_TEST_URL})",
        "",
    ]
    return "\n".join(lines)

