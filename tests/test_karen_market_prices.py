from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

from luminus_harness import gemma_answer, market_prices
from luminus_harness.rate_limit import SlidingWindowRateLimiter

TODAY = datetime.now(market_prices.BRUSSELS).date().isoformat()


def market(**spot_overrides):
    return {
        "spot": {"unit": "EUR/MWh", "today": {
            "date": TODAY, "avg": 221.97, "min": 176.11, "max": 297.93, "cheapest_hours": [0, 3, 4], **spot_overrides,
        }},
        "contracts": {"as_of": TODAY, "suppliers": [
            {"name": "Luminus", "status": "verified", "product_name": "BasicFlex Online", "price_per_kwh_eur": 0.1919,
             "source_url": "https://www.luminus.be/tariefkaart.pdf", "retrieved_at": TODAY},
            {"name": "Engie", "status": "unverified", "product_name": "Easy variabel", "price_per_kwh_eur": None},
            {"name": "Frank Energie", "status": "verified", "product_name": "Frank Energie Variabel",
             "price_per_kwh_eur": 0.186786, "source_url": "https://www.frankenergie.be/tariefkaart.pdf"},
            {"name": "Mega", "status": "unverified", "product_name": "Mega Flex", "price_per_kwh_eur": 0.10},
        ]},
        "sources": [{"title": "Energy-Charts (Fraunhofer ISE) · day-ahead BE", "url": "https://www.energy-charts.info/"}],
    }


@pytest.mark.parametrize("question", [
    "look up energy prices",
    "can you look up the cheapest energy prices",
    "what is the electricity price today",
    "wat zijn de stroomprijzen vandaag",
    "zoek de energieprijzen op",
    "zoek de beste energieprijzen",
    "wat is de stroomprijs vandaag",
    "wat is de goedkoopste stroom",
    "Hallo, wat kost stroom vandaag?",
])
def test_plain_price_questions_are_answered_from_market_data(question):
    assert market_prices.is_market_price_question(question)


@pytest.mark.parametrize("question", [
    "Vergelijk aanbiedingen",
    "compare offers",
    "Wat is de elektriciteitsprijs volgens CREG?",
    "Hoeveel kost aardgas per kWh?",
    "Wat is het capaciteitstarief?",
    "Wat is het sociaal tarief voor elektriciteit?",
    "Waarom is mijn energiefactuur zo hoog?",
    "Wat kost het om mijn energiecontract op te zeggen?",
    "Stroomprijs voor 3500 kWh in 9000",
    "Wie wint de Ronde van Vlaanderen?",
])
def test_other_questions_keep_their_own_route(question):
    assert not market_prices.is_market_price_question(question)


def test_dutch_reply_shows_todays_prices_and_only_verified_suppliers_cheapest_first():
    reply = market_prices.market_price_reply(market(), "nl")
    answer = reply["answer"]
    assert "vandaag gemiddeld 22,2 cent per kWh, tussen 17,6 en 29,8 cent" in answer
    assert "rond 0u, 3u en 4u" in answer
    assert answer.index("Frank Energie Variabel: 18,7 cent/kWh") < answer.index("Luminus BasicFlex Online: 19,2 cent/kWh")
    assert "Engie" not in answer and "Mega" not in answer
    assert "postcode" not in answer, "No comparison pitch the user didn't ask for"
    assert reply["processing"] == "market-data"
    assert [source["url"] for source in reply["sources"]] == [
        "https://www.energy-charts.info/",
        "https://www.frankenergie.be/tariefkaart.pdf",
        "https://www.luminus.be/tariefkaart.pdf",
    ]


def test_english_question_gets_an_english_reply():
    reply = market_prices.market_price_reply(market(), market_prices.question_language("look up energy prices"))
    assert reply["answer"].startswith("The Belgian wholesale electricity price (day-ahead) today averages 22.2 cents per kWh")
    assert "postcode" not in reply["answer"]


def test_an_older_spot_day_is_named_by_its_date():
    reply = market_prices.market_price_reply(market(date="2026-10-01"), "nl")
    assert "is op 2026-10-01 gemiddeld" in reply["answer"]


def test_missing_spot_values_give_no_reply():
    assert market_prices.market_price_reply(market(avg=None), "nl") is None
    assert market_prices.market_price_reply({}, "nl") is None


@pytest.fixture
def api(monkeypatch):
    import energy_voice_app as app

    monkeypatch.setattr(app, "_api_rate_limiter", SlidingWindowRateLimiter(requests=100, window_seconds=60, max_clients=100))
    hosted = AsyncMock(return_value={"answer": "Bestaand antwoord", "sources": []})
    monkeypatch.setattr(app, "answer_energy_question", hosted)
    with TestClient(app.api_app) as client:
        yield client, app, hosted


def ask(api, question, session=None):
    response = api[0].post("/api/answer", json={"question": question, "comparison_session_id": session})
    assert response.status_code == 200, response.text
    return response.json()


def test_price_question_gets_prices_instead_of_the_comparison_form(api, monkeypatch):
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=market()))
    reply = ask(api, "zoek de beste energieprijzen")
    assert "22,2 cent per kWh" in reply["answer"]
    assert "postcode" not in reply["answer"].split("\n")[0]
    api[2].assert_not_awaited()


def test_unavailable_market_data_falls_back_to_the_existing_route(api):
    reply = ask(api, "wat zijn de stroomprijzen vandaag")
    assert reply["answer"] == "Bestaand antwoord"


def test_comparison_question_gets_supplier_cards_and_the_comparator(api, monkeypatch):
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=market()))
    reply = ask(api, "Vergelijk stroomleveranciers")
    assert reply["processing"] == "offer-comparison"
    assert reply["answer"].startswith("Dit zijn de goedkoopste contracten van vandaag.")
    assert reply["visual"]["lead"].endswith("V-test (Vlaamse Nutsregulator).")
    assert reply["visual"]["groups"] and "day" not in reply["visual"]
    assert reply["suggested_sources"][0]["url"] == "https://www.vtest.be/"
    assert "comparison_session_id" not in reply and "feedback_token" in reply
    api[2].assert_not_awaited()


def test_how_to_compare_leads_with_the_official_comparators(api, monkeypatch):
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=market()))
    reply = ask(api, "Wat is de makkelijkste manier om energieprijzen te vergelijken?")
    assert reply["answer"].startswith("De makkelijkste manier is een officiële vergelijker: op V-test")
    assert "CREG-scan" in reply["answer"].split("\n")[0]
    assert [source["title"] for source in reply["suggested_sources"]] == ["V-test (Vlaamse Nutsregulator)", "CREG-scan"]


def test_comparison_in_brussels_points_to_brusim(api, monkeypatch):
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=market()))
    reply = ask(api, "goedkoopste energieleverancier in Brussel")
    # The tariff cards are Flemish: Brussels gets BruSim, not Flemish prices (swarm audit, PR 2).
    assert reply["processing"] == "regional-tariff"
    assert reply["sources"][0]["title"] == "BruSim (BRUGEL)" and "cent" not in reply["answer"]


def test_an_old_comparison_token_is_ignored(api, monkeypatch):
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=market()))
    reply = ask(api, "wat kost stroom", "x" * 40)
    assert reply["processing"] == "market-data"


@pytest.mark.asyncio
async def test_english_small_talk_falls_back_in_english(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    result = await gemma_answer.answer_energy_question("hi, how are you?", [])
    assert result["answer"] == gemma_answer._SMALL_TALK_FALLBACK_EN["how_are_you"]


@pytest.mark.asyncio
async def test_english_energy_question_without_sources_admits_it_does_not_know(monkeypatch):
    async def no_pages(*_args, **_kwargs):
        return []

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gemma_answer, "search_energy_pages", no_pages)
    def generate(prompt, system_instruction=None):
        if system_instruction is gemma_answer._SEARCH_TRANSLATION_INSTRUCTION:
            return "Wat is de warmtepomppremie in Wallonië?"
        # An unsourced answer that names an amount is never shown.
        return "The premium is 3,000 euro."

    monkeypatch.setattr(gemma_answer, "_generate", generate)
    result = await gemma_answer.answer_energy_question("What is the heat pump subsidy in Wallonia?", [])
    assert result["answer"] == gemma_answer._NO_SOURCE_REPLY["en"]


@pytest.mark.parametrize(
    ("question", "lang"),
    [
        ("quel est le prix de l'électricité aujourd'hui ?", "fr"),
        ("Pourquoi mon acompte est-il différent de ma facture annuelle ?", "fr"),
        ("bonjour, ça va ?", "fr"),
        ("what's the capital of France?", "en"),
        ("wat zijn de stroomprijzen vandaag", "nl"),
        ("ok", "nl"),
    ],
)
def test_question_language(question, lang):
    assert market_prices.question_language(question) == lang


def test_french_price_question_gets_a_french_reply():
    question = "quel est le prix de l'électricité aujourd'hui ?"
    assert market_prices.is_market_price_question(question)
    reply = market_prices.market_price_reply(market(), market_prices.question_language(question))
    assert reply["answer"].startswith("Le prix de gros de l'électricité en Belgique")
    assert "code postal" not in reply["answer"]


@pytest.mark.asyncio
async def test_small_talk_names_the_reply_language(monkeypatch):
    prompts = []

    def generate(prompt, system_instruction=None):
        prompts.append(prompt)
        return "I only know about energy, sorry!"

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gemma_answer, "_generate", generate)
    await gemma_answer.answer_small_talk("what's the capital of France?", "off_topic")
    assert prompts[-1].endswith("ANTWOORDTAAL: Engels")


@pytest.mark.asyncio
async def test_french_energy_question_searches_in_dutch_and_answers_in_french(monkeypatch):
    searched = []

    async def pages(query, *_args, **_kwargs):
        searched.append(query)
        return [{"title": "Energiesparen", "url": "https://example.org", "content": "Voorschotten zijn een raming."}]

    def generate(prompt, system_instruction=None):
        if system_instruction is gemma_answer._SEARCH_TRANSLATION_INSTRUCTION:
            return "Waarom verschilt mijn voorschot van mijn jaarafrekening?"
        assert prompt.endswith("ANTWOORDTAAL: Frans")
        assert "Pourquoi mon acompte" in prompt
        return "Votre acompte est une estimation."

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(gemma_answer, "search_energy_pages", pages)
    monkeypatch.setattr(gemma_answer, "_generate", generate)
    result = await gemma_answer.answer_energy_question(
        "Pourquoi mon acompte est-il différent de ma facture annuelle ?", []
    )
    assert result["answer"] == "Votre acompte est une estimation."
    assert searched and "voorschot" in searched[0]


def test_price_replies_carry_a_chart_with_hourly_prices_and_cheapest_first_bars():
    points = [[f"{hour:02d}:{minute:02d}", 200.0 + hour] for hour in range(24) for minute in (0, 15, 30, 45)]
    visual = market_prices.market_price_reply(market(points=points), "nl")["visual"]
    assert visual["kind"] == "prices" and visual["lead"].startswith("De groothandelsprijs")
    assert visual["day"]["points"][:2] == [["00:00", 20.0], ["01:00", 20.1]], "Quarter hours become hourly cents per kWh"
    assert len(visual["day"]["points"]) == 24 and visual["day"]["cheapest_hours"] == [0, 3, 4]
    assert visual["groups"] == [{"title": "Variabel", "items": [
        {"label": "Frank Energie Variabel", "value": 18.7}, {"label": "Luminus BasicFlex Online", "value": 19.2},
    ]}]
    assert "day" not in market_prices.market_price_reply(market(), "nl")["visual"], "No curve without points"


def test_after_midnight_the_evening_runs_tomorrow_is_today():
    from datetime import date, timedelta

    yesterday = (date.fromisoformat(TODAY) - timedelta(days=1)).isoformat()
    data = market(date=yesterday, avg=100.0, min=90.0, max=110.0)
    data["spot"]["tomorrow"] = {"date": TODAY, "avg": 221.97, "min": 176.11, "max": 297.93, "cheapest_hours": [1]}
    answer = market_prices.market_price_reply(data, "nl")["answer"]
    assert "vandaag gemiddeld 22,2 cent" in answer and "rond 1u" in answer
    data["spot"]["tomorrow"]["date"] = "2099-01-01"
    assert f"op {yesterday} gemiddeld 10,0 cent" in market_prices.market_price_reply(data, "nl")["answer"]


def test_today_summary_gives_this_hours_price_and_the_next_cheap_hour():
    points = [[f"{hour:02d}:{minute:02d}", 80.0 + hour] for hour in range(24) for minute in (0, 15, 30, 45)]
    data = market(points=points, cheapest_hours=[3, 14, 15])
    now = datetime.fromisoformat(f"{TODAY}T09:20:00").replace(tzinfo=market_prices.BRUSSELS)
    assert market_prices.today_summary(data, now) == {
        "date": TODAY, "hour": 9, "now_cents": 8.9, "cheapest_hour": 14,
        "source": {"title": "Energy-Charts (Fraunhofer ISE) · day-ahead BE", "url": "https://www.energy-charts.info/"},
    }
    late = now.replace(hour=20)
    assert market_prices.today_summary(data, late)["cheapest_hour"] is None
    assert market_prices.today_summary(market(), now) is None, "No quarter-hour points, no price to show"


def test_api_today_returns_the_summary_or_nothing(api, monkeypatch):
    import energy_voice_app as app

    points = [[f"{hour:02d}:00", 100.0] for hour in range(24)]
    monkeypatch.setattr(app, "load_market_data", AsyncMock(return_value=market(points=points)))
    body = api[0].get("/api/today").json()
    assert body["now_cents"] == 10.0 and body["date"] == TODAY
    monkeypatch.setattr(app, "load_market_data", AsyncMock(return_value=None))
    assert api[0].get("/api/today").json() == {}


def _cards():
    def card(name, product, kind, price, fee, unit="per_year"):
        return {"name": name, "product_name": product, "contract_type": kind, "status": "verified",
                "price_per_kwh_eur": price, "standing_charge_amount": fee, "standing_charge_unit": unit,
                "source_url": f"https://example.test/{product.replace(' ', '-')}.pdf"}
    return {"contracts": {
        "suppliers": [card("OCTA+", "OCTA+ SmartVariabel", "variable", 0.1946, 65),
                      card("OCTA+", "OCTA+ Elektriciteit Fixed", "fixed", 0.1838, 65),
                      card("Eneco", "Eneco Zon & Wind Flex", "variable", 0.1949, 65)],
        "gas_suppliers": [card("OCTA+", "OCTA+ Gas Fixed", "fixed", 0.0825, 65)],
    }}


@pytest.mark.asyncio
@pytest.mark.parametrize(("question", "products"), [
    ("Hoeveel kost stroom bij Octa+ met een vast contract?", ["OCTA+ Elektriciteit Fixed"]),
    ("Wat is de vaste vergoeding van Eneco Zon en Wind Flex?", ["Eneco Zon & Wind Flex"]),
    ("Wat kost gas bij Octa+?", ["OCTA+ Gas Fixed"]),
    ("Wat kost stroom bij OCTA+?", ["OCTA+ SmartVariabel", "OCTA+ Elektriciteit Fixed"]),
])
async def test_a_named_supplier_price_question_gets_that_supplier_s_cards(monkeypatch, question, products):
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=_cards()))
    reply = await market_prices.answer_supplier_price_question(question)
    assert reply["processing"] == "supplier-tariff-card"
    assert [source["title"] for source in reply["sources"]] == products
    assert "vaste vergoeding € 65 per jaar" in reply["answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "Hoe zeg ik mijn contract bij Eneco op?",
    "Is Octa+ goedkoper dan Eneco?",
    "Wat kost opzeggen bij Octa+?",
    "Wat kost stroom vandaag?",
    "Wat kost stroom bij Luminus?",  # no verified Luminus card in this data
])
async def test_other_supplier_questions_keep_their_own_route(monkeypatch, question):
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=_cards()))
    assert await market_prices.answer_supplier_price_question(question) is None


def test_chat_ranks_and_shows_prices_on_one_cost_basis():
    """Review of 930e46e: a card that lists green power and CHP apart is not cheaper than one that includes them."""
    data = market()
    data["contracts"]["suppliers"] = [
        {"name": "Luminus", "status": "verified", "product_name": "BasicFlex Online", "price_per_kwh_eur": 0.2394,
         "green_wkk_eur_per_kwh": 0.0, "source_url": "https://www.luminus.be/tariefkaart.pdf"},
        {"name": "Eneco", "status": "verified", "product_name": "Eneco Zon & Wind Flex", "price_per_kwh_eur": 0.2268,
         "green_wkk_eur_per_kwh": 0.0151, "source_url": "https://www.eneco.be/tariefkaart.pdf"},
        {"name": "Energyvision", "status": "verified", "product_name": "Goedkope stroom", "price_per_kwh_eur": 0.10,
         "green_wkk_eur_per_kwh": None, "source_url": "https://www.energyvision.be/tariefkaart.pdf"},
        {"name": "Aspiravi", "status": "verified", "product_name": "Eco Plus Flex", "price_per_kwh_eur": 0.10,
         "green_wkk_eur_per_kwh": 0.0157, "price_basis": "realized_last_month", "source_url": "https://aspiravi.be/t.pdf"},
    ]
    answer = market_prices.market_price_reply(data, "nl")["answer"]
    assert "met groene stroom en WKK" in answer
    # 23,94 against 22,68 + 1,51 = 24,19: the order of the bare prices turns round.
    assert answer.index("Luminus BasicFlex Online: 23,9 cent/kWh") < answer.index("Eneco Zon & Wind Flex: 24,2 cent/kWh")
    # Unknown surcharge, and last month's realized price: not ranked.
    assert "Energyvision" not in answer and "Aspiravi" not in answer
    assert market_prices.kwh_price({"price_per_kwh_eur": 0.2268, "green_wkk_eur_per_kwh": 0.0151}) == pytest.approx(0.2419)
    assert market_prices.kwh_price({"price_per_kwh_eur": 0.0835}) == 0.0835  # gas cards carry no surcharge


@pytest.mark.asyncio
async def test_supplier_answer_says_the_cost_basis_of_its_prices(monkeypatch):
    data = market()
    data["contracts"]["suppliers"] = [{"name": "Eneco", "status": "verified", "product_name": "Eneco Zon & Wind Flex",
                                       "price_per_kwh_eur": 0.2268, "green_wkk_eur_per_kwh": 0.0151,
                                       "standing_charge_amount": 65.0, "standing_charge_unit": "per_year"}]
    data["contracts"]["gas_suppliers"] = [{"name": "Eneco", "status": "verified", "product_name": "Eneco Aardgas Flex",
                                           "price_per_kwh_eur": 0.1059, "standing_charge_amount": 65.0,
                                           "standing_charge_unit": "per_year"}]
    monkeypatch.setattr(market_prices, "load_market_data", AsyncMock(return_value=data))
    power = (await market_prices.answer_supplier_price_question("Wat kost stroom bij Eneco?"))["answer"]
    assert "24,2 cent/kWh" in power and "Energieprijs met groene stroom en WKK, incl. 6% btw in Vlaanderen" in power
    gas = (await market_prices.answer_supplier_price_question("Wat kost gas bij Eneco?"))["answer"]
    assert "10,6 cent/kWh" in gas and "Energieprijs incl. 6% btw in Vlaanderen" in gas and "WKK" not in gas
