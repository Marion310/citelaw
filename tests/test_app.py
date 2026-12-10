import unittest
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

import app as app_module


SAMPLE_CAP_CASE = {
    "id": 11301409,
    "name": "BROWN et al. v. BOARD OF EDUCATION OF TOPEKA et al.",
    "name_abbreviation": "Brown v. Board of Education",
    "decision_date": "1954-05-17",
    "citations": [{"type": "official", "cite": "347 U.S. 483"}],
    "court": {"name": "Supreme Court of the United States"},
    "analysis": {"word_count": 4382},
    "casebody": {
        "opinions": [
            {
                "type": "majority",
                "author": "Mr. Chief Justice Warren",
                "text": "We conclude that in the field of public education the doctrine of separate but equal has no place.",
            }
        ]
    },
    "cites_to": [],
}


SAMPLE_STATE_CASE = {
    "id": 999,
    "name": "RIDER v. COUNTY OF SAN DIEGO",
    "name_abbreviation": "Rider v. County of San Diego",
    "decision_date": "1991-12-19",
    "citations": [{"type": "official", "cite": "1 Cal. 4th 1"}],
    "court": {"name": "Supreme Court of California"},
    "analysis": {"word_count": 100},
    "casebody": {"opinions": [{"type": "majority", "author": "Justice Test", "text": "A state case."}]},
    "cites_to": [],
}


class CitelawTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_context = TestClient(app_module.app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)

    def setUp(self):
        app_module.CACHE.clear()

    def test_health(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["curated_cases"], 46)
        self.assertEqual(body["cap_volumes"], 572)

    def test_static_and_spa(self):
        index = self.client.get("/")
        self.assertEqual(index.status_code, 200)
        self.assertIn("Citelaw", index.text)
        css = self.client.get("/static/styles.css")
        self.assertEqual(css.status_code, 200)
        self.assertIn("text/css", css.headers["content-type"])
        js = self.client.get("/static/app.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("javascript", js.headers["content-type"])
        self.assertEqual(self.client.get("/does-not-exist").status_code, 200)

    def test_security_headers(self):
        response = self.client.get("/api/health")
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(response.headers["x-frame-options"], "SAMEORIGIN")
        self.assertIn("strict-origin", response.headers["referrer-policy"])

    def test_landmark_library(self):
        response = self.client.get("/api/cases/landmark")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 46)
        names = {case["name"] for case in body["cases"]}
        self.assertIn("Brown v. Board of Education", names)
        self.assertIn("Dobbs v. Jackson Women’s Health Organization", names)

    def test_volume_validation(self):
        self.assertEqual(self.client.get("/api/cases/volume/0").status_code, 400)
        self.assertEqual(self.client.get("/api/cases/volume/573").status_code, 400)

    def test_volume_loading(self):
        async def fake_fetch(request, url, params=None, ttl=0):
            self.assertIn("CasesMetadata.json", url)
            return [
                {
                    "id": 1,
                    "name_abbreviation": "Brown v. Board of Education",
                    "decision_date": "1954-05-17",
                    "citations": [{"type": "official", "cite": "347 U.S. 483"}],
                    "file_name": "0483-01",
                }
            ]

        with patch.object(app_module, "fetch_json", fake_fetch):
            response = self.client.get("/api/cases/volume/347")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["cases"][0]["path"], "/us/347/0483-01")

    def test_case_document(self):
        async def fake_fetch(request, url, params=None, ttl=0):
            return SAMPLE_CAP_CASE

        with patch.object(app_module, "fetch_json", fake_fetch):
            response = self.client.get("/api/cases/document", params={"path": "/us/347/0483-01"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["title"], "Brown v. Board of Education")
        self.assertEqual(body["citation"], "347 U.S. 483")
        self.assertIn("separate but equal", body["opinions"][0]["text"])
        self.assertTrue(body["source_url"].endswith(".pdf"))

    def test_case_document_rejects_bad_path(self):
        response = self.client.get("/api/cases/document", params={"path": "../../etc/passwd"})
        self.assertEqual(response.status_code, 400)

    def test_public_pdf_urls(self):
        self.assertIn("static.case.law", app_module.case_public_url("/us/347/0483-01"))
        self.assertTrue(app_module.case_public_url("/us/347/0483-01").endswith("0483-01.pdf"))
        self.assertIn("USREPORTS-570.pdf", app_module.case_public_url("/us/570/0529-01"))

    def test_search_combines_sources(self):
        async def fake_ecfr(request, query, page, per_page=8):
            return {
                "results": [
                    {
                        "id": "ecfr-test",
                        "type": "regulation",
                        "title": "Definition of individualized education program",
                        "citation": "34 C.F.R. § 300.320",
                        "source": "Electronic Code of Federal Regulations",
                        "source_url": "https://www.ecfr.gov/current/title-34/section-300.320",
                        "snippet": "A regulation result.",
                    }
                ],
                "total": 1,
            }

        async def fake_register(request, query, page, per_page=8):
            return {
                "results": [
                    {
                        "id": "fr-test",
                        "type": "register",
                        "title": "A proposed education rule",
                        "citation": "Proposed Rule · 2026-00001",
                        "source": "Federal Register",
                        "source_url": "https://www.federalregister.gov/documents/2026/01/01/2026-00001/test",
                        "snippet": "A Federal Register result.",
                    }
                ],
                "total": 1,
            }

        async def fake_empty(request, query, page, per_page=8):
            return {"results": [], "total": 0}

        async def fake_secondary(request, query, page=1, per_page=12):
            return {"results": [], "total": 0}

        async def fake_statelaw(request, query, page=1, per_page=12):
            return {"results": [], "total": 0}

        async def fake_dockets(request, query, page=1, per_page=8):
            return {"results": [], "total": 0}

        with patch.object(app_module, "search_ecfr", fake_ecfr), patch.object(
            app_module, "search_federal_register", fake_register
        ), patch.object(app_module, "uscode_search", lambda q, p: {"results": [], "total": 0}), patch.object(
            app_module, "rules_search", lambda q, p: {"results": [], "total": 0}
        ), patch.object(app_module, "state_law_search", fake_statelaw), patch.object(
            app_module, "secondary_search", fake_secondary
        ), patch.object(app_module, "docket_search", fake_dockets):
            response = self.client.get("/api/search", params={"q": "school segregation equal protection"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreaterEqual(body["counts"]["cases"], 1)
        self.assertEqual(body["counts"]["regulations"], 1)
        self.assertEqual(body["counts"]["register"], 1)
        self.assertTrue(body["digest"]["points"])
        self.assertEqual(body["warnings"], [])

    def test_search_validates_query(self):
        self.assertEqual(self.client.get("/api/search", params={"q": "a"}).status_code, 422)
        self.assertEqual(self.client.get("/api/search", params={"q": "valid", "source": "invalid"}).status_code, 422)

    def test_citation_verification(self):
        async def fake_fetch(request, url, params=None, ttl=0):
            if "/999/" in url:
                raise httpx.ConnectError("Volume not found")
            if "static.case.law" in url:
                return SAMPLE_CAP_CASE
            if "ecfr.gov" in url:
                return {
                    "results": [
                        {
                            "type": "Section",
                            "hierarchy": {"title": "34", "section": "300.320", "part": "300"},
                            "headings": {"section": "Definition of individualized education program."},
                        }
                    ]
                }
            raise AssertionError(url)

        text = "See 347 U.S. 483 and 34 C.F.R. § 300.320. Also check 999 U.S. 999."
        with patch.object(app_module, "fetch_json", fake_fetch):
            response = self.client.post("/api/citations/verify", json={"text": text})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 3)
        self.assertEqual(body["verified"], 2)
        statuses = {result["normalized"]: result["status"] for result in body["results"]}
        self.assertEqual(statuses["347 U.S. 483"], "verified")
        self.assertEqual(statuses["34 C.F.R. § 300.320"], "verified")
        self.assertEqual(statuses["999 U.S. 999"], "unverified")

    def test_no_supported_citations(self):
        response = self.client.post("/api/citations/verify", json={"text": "No citations in this passage."})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["count"], 0)

    def test_ask_without_model_is_extractive(self):
        async def fake_search(request, query, source, page):
            return {
                "counts": {"cases": 1, "regulations": 0, "register": 0},
                "cases": [
                    {
                        "title": "Brown v. Board of Education",
                        "citation": "347 U.S. 483",
                        "source_url": "https://static.case.law/us/347/case-pdfs/0483-01.pdf",
                        "snippet": "A landmark education decision.",
                    }
                ],
                "regulations": [],
                "register": [],
                "digest": {"summary": "One matching case.", "points": [{"text": "Brown v. Board of Education."}]},
            }

        with patch.object(app_module, "run_search", fake_search), patch.dict(
            "os.environ", {"CITELAW_AI_API_KEY": "", "CITELAW_AI_MODEL": ""}
        ):
            response = self.client.post("/api/ask", json={"question": "What did Brown hold?"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["mode"], "extractive")
        self.assertIn("One matching case", body["answer"])

    def test_ask_with_openai_compatible_model(self):
        async def fake_search(request, query, source, page):
            return {
                "counts": {"cases": 1, "regulations": 0, "register": 0},
                "cases": [
                    {
                        "title": "Brown v. Board of Education",
                        "citation": "347 U.S. 483",
                        "source_url": "https://static.case.law/us/347/case-pdfs/0483-01.pdf",
                        "snippet": "A landmark education decision.",
                    }
                ],
                "regulations": [],
                "register": [],
                "digest": {"summary": "One matching case.", "points": []},
            }

        class FakeResponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {"choices": [{"message": {"content": "Brown held that segregated public schools violate equal protection. [1]"}}]}

        captured = {}

        async def fake_post(url, **kwargs):
            captured["url"] = url
            captured["headers"] = kwargs.get("headers")
            captured["json"] = kwargs.get("json")
            return FakeResponse()

        with patch.object(app_module, "run_search", fake_search), patch.dict(
            "os.environ",
            {
                "CITELAW_AI_API_KEY": "test-key",
                "CITELAW_AI_MODEL": "test-model",
                "CITELAW_AI_BASE_URL": "https://models.example/v1",
            },
        ), patch.object(self.client.app.state.http, "post", fake_post):
            response = self.client.post("/api/ask", json={"question": "What did Brown hold?"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["mode"], "ai")
        self.assertEqual(body["model"], "test-model")
        self.assertIn("equal protection", body["answer"])
        self.assertEqual(captured["url"], "https://models.example/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-key")
        self.assertIn("Brown v. Board of Education", captured["json"]["messages"][1]["content"])

    def test_uscode_search_and_section(self):
        response = self.client.get("/api/uscode/search", params={"q": "42 U.S.C. 1983"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["available"])
        self.assertGreaterEqual(body["total"], 1)
        self.assertEqual(body["results"][0]["citation"], "42 U.S.C. § 1983")
        section = self.client.get("/api/uscode/section", params={"title": "42", "section": "1983"})
        self.assertEqual(section.status_code, 200)
        self.assertEqual(section.json()["citation"], "42 U.S.C. § 1983")
        self.assertGreater(len(section.json()["text"]), 100)

    def test_uscode_citation_verification(self):
        text = "42 U.S.C. § 1983. Also 99 U.S.C. § 99999."
        response = self.client.post("/api/citations/verify", json={"text": text})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        statuses = {result["normalized"]: result["status"] for result in body["results"]}
        self.assertEqual(statuses["42 U.S.C. § 1983"], "verified")
        self.assertEqual(statuses["99 U.S.C. § 99999"], "unverified")
        self.assertEqual(body["verified"], 1)

    def test_rules_and_forms(self):
        response = self.client.get("/api/rules/search", params={"q": "summary judgment"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertGreaterEqual(body["total"], 1)
        rules = [item for item in body["results"] if item["type"] == "rule"]
        self.assertTrue(rules)
        detail = self.client.get(f"/api/rules/{rules[0]['id']}")
        self.assertEqual(detail.status_code, 200)
        self.assertGreater(len(detail.json()["text"]), 50)
        forms = self.client.get("/api/rules/search", params={"q": "summons"})
        form_results = [item for item in forms.json()["results"] if item["type"] == "form"]
        self.assertTrue(form_results)

    def test_states_directory(self):
        response = self.client.get("/api/states/directory")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 51)
        self.assertTrue(all(state.get("court_rules_url") for state in body["states"]))
        self.assertGreaterEqual(body["state_code_count"], 50)

    def test_state_law_search(self):
        async def fake_fetch(request, url, params=None, ttl=0):
            if "openlegalcodes" in url and url.endswith("/search"):
                return {
                    "data": {
                        "results": [
                            {
                                "jurisdictionId": "ca-civ",
                                "jurisdictionName": "California Civil Code",
                                "path": "title-preliminary",
                                "num": "§ 1",
                                "heading": "Rights and duties",
                                "snippet": "California statutory text.",
                                "url": "https://openlegalcodes.org/ca/civil-code/1",
                            }
                        ]
                    }
                }
            raise AssertionError(url)

        with patch.object(app_module, "fetch_json", fake_fetch):
            response = self.client.get("/api/states/search", params={"q": "California civil code"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["results"])
        self.assertEqual(body["state"]["code"], "CA")
        self.assertTrue(any(item["source"] == "Open Legal Codes" for item in body["results"]))

    def test_docket_search(self):
        async def fake_fetch(request, url, params=None, ttl=0):
            self.assertIn("archive.org", url)
            return {
                "response": {
                    "numFound": 1,
                    "docs": [
                        {
                            "identifier": "gov.uscourts.test.1",
                            "title": "Test v. Example",
                            "description": "A federal docket record.",
                            "date": "2026-01-01",
                        }
                    ],
                }
            }

        with patch.object(app_module, "fetch_json", fake_fetch):
            response = self.client.get("/api/dockets/search", params={"q": "civil rights"})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["results"][0]["source"], "RECAP / Internet Archive")

    def test_wex_and_rss_secondary_logic(self):
        self.assertTrue(app_module.WEX_ENTRIES)
        self.assertTrue(app_module.search_wex("negligence", 3))
        rss = """<rss><channel><item><title>Civil Rights Guide</title><link>https://example.org/guide</link><description>A practical guide.</description></item></channel></rss>"""
        results = app_module.parse_rss_items(rss, "Test Source", "Public domain", "civil rights", 2)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Civil Rights Guide")

    def test_cited_by_network(self):
        if not app_module.citation_network_available():
            self.skipTest("Citation network not built")
        response = self.client.get("/api/cases/cited-by", params={"path": "/us/347/0483-01"})
        self.assertEqual(response.status_code, 200)
        self.assertGreater(response.json()["total"], 10)

    def test_state_reporter_catalog_and_volume(self):
        response = self.client.get("/api/reporters")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["count"], 401)
        self.assertTrue(any(reporter["slug"] == "cal-4th" for reporter in body["reporters"]))

        async def fake_fetch(request, url, params=None, ttl=0):
            self.assertIn("cal-4th/1/CasesMetadata.json", url)
            return [
                {
                    "id": 999,
                    "name_abbreviation": "Rider v. County of San Diego",
                    "decision_date": "1991-12-19",
                    "citations": [{"type": "official", "cite": "1 Cal. 4th 1"}],
                    "file_name": "0001-01",
                }
            ]

        with patch.object(app_module, "fetch_json", fake_fetch):
            volume = self.client.get("/api/reporters/cal-4th/volume/1")
        self.assertEqual(volume.status_code, 200)
        self.assertEqual(volume.json()["count"], 1)
        self.assertEqual(volume.json()["cases"][0]["path"], "/cal-4th/1/0001-01")

    def test_state_reporter_citation(self):
        matches = app_module.find_state_citations("See 1 Cal. 4th 1.", 3)
        self.assertTrue(matches)
        self.assertEqual(matches[0]["slug"], "cal-4th")

        async def fake_fetch(request, url, params=None, ttl=0):
            self.assertIn("cal-4th/1/cases/0001-01.json", url)
            return SAMPLE_STATE_CASE

        with patch.object(app_module, "fetch_json", fake_fetch):
            response = self.client.post("/api/citations/verify", json={"text": "See 1 Cal. 4th 1."})
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["verified"], 1)
        self.assertEqual(body["results"][0]["normalized"], "1 Cal. 4th 1")
        self.assertEqual(body["results"][0]["title"], "Rider v. County of San Diego")

    def test_unknown_api(self):
        self.assertEqual(self.client.get("/api/not-a-route").status_code, 404)


if __name__ == "__main__":
    unittest.main()
