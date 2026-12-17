"""Manufacturer-shaped messages replayed from the vendor's own examples (rule 15)."""

import http.client
import json
import threading
import unittest
from http.server import HTTPServer
from unittest.mock import patch

import api
import fixture_messages
from api import MockAPIHandler


class TestFixtureMessages(unittest.TestCase):

    def test_every_fixture_is_listed_by_assay_and_outcome(self):
        listed = fixture_messages.list_fixtures("genexpert")

        self.assertEqual(
            {"hivvl", "cov-flu-rsv-plus", "cov-flu-plus", "cov-plus", "xpress"}, set(listed))
        self.assertIn("below-40", listed["hivvl"])
        self.assertIn("no-result", listed["cov-flu-rsv-plus"])
        self.assertIn("presumptive-positive", listed["xpress"])

    def test_the_sample_patient_and_instrument_codes_are_substituted(self):
        message = fixture_messages.render(
            "genexpert", "hivvl", "below-40", sample_id="ACC-1", patient_id="MRN-9",
            patient_name="Roe^Jane", instrument_codes={"HIVVL": "HIVU"})

        records = message.strip().split("\n")
        self.assertEqual("MRN-9", records[1].split("|")[4])
        self.assertEqual("Roe^Jane", records[1].split("|")[5])
        self.assertTrue(records[2].startswith("O|1|ACC-1||^^^HIVU|"), records[2])
        self.assertIn("^^^HIVU^Xpert HIV-1 Viral Load XC^3^^|DETECTED^|", message)
        self.assertNotIn("{", message)

    def test_without_overrides_the_profiles_code_is_sent_and_no_patient(self):
        message = fixture_messages.render("genexpert", "hivvl", "quantified", sample_id="ACC-2")

        records = message.strip().split("\n")
        self.assertEqual("", records[1].split("|")[4])
        self.assertEqual("^^^^", records[1].split("|")[5])
        self.assertTrue(records[2].startswith("O|1|ACC-2||^^^HIVVL|"))

    def test_a_control_outcome_is_its_patient_fixture_with_action_code_q_and_no_patient(self):
        for assay, control, patient in (
            ("hivvl", "control-quantified", "quantified"),
            ("hivvl", "control-above-1e7", "above-1e7"),
            ("cov-flu-rsv-plus", "control-all-positive", "all-positive"),
            ("cov-flu-rsv-plus", "control-flu-a-positive", "flu-a-positive"),
        ):
            control_records = fixture_messages.render("genexpert", assay, control, sample_id="QC-1").split("\n")
            patient_records = fixture_messages.render("genexpert", assay, patient, sample_id="QC-1").split("\n")

            self.assertEqual("P|1", control_records[1], control)
            order = control_records[2].split("|")
            self.assertEqual("Q", order[11], control)
            self.assertEqual("ORH", order[15], control)
            self.assertEqual(
                [r for r in patient_records if not r.startswith(("P|", "O|"))],
                [r for r in control_records if not r.startswith(("P|", "O|"))], control)

    def test_the_message_time_replaces_the_header_time(self):
        message = fixture_messages.render("genexpert", "hivvl", "control-quantified", sample_id="QC-1")

        resent = fixture_messages.with_message_time(message, "20261010120000")

        self.assertEqual("20261010120000", resent.split("\n")[0].split("|")[13])
        self.assertEqual(message.split("\n")[1:], resent.split("\n")[1:])

    def test_hl7_fixtures_are_listed_and_filled_like_astm_ones(self):
        self.assertEqual({"cbc": ["analysis-result", "manual-count", "xr-qc"]},
                         fixture_messages.list_fixtures("mindray-bc5380"))

        message = fixture_messages.render(
            "mindray-bc5380", "cbc", "analysis-result", sample_id="ACC-5", patient_id="MRN-1",
            patient_name="Roe^Jane")

        segments = message.strip().split("\n")
        self.assertEqual("MRN-1^^^^MR", segments[1].split("|")[3])
        self.assertEqual("Roe^Jane", segments[1].split("|")[5])
        self.assertEqual(["ACC-5"], [s.split("|")[3] for s in segments if s.startswith("OBR|")])
        self.assertNotIn("{", message)

    def test_the_routine_cbc_is_the_automated_count_and_the_manual_count_adds_a_microscope_exam(self):
        routine = fixture_messages.render("mindray-bc5380", "cbc", "analysis-result", sample_id="ACC-6")
        manual = fixture_messages.render("mindray-bc5380", "cbc", "manual-count", sample_id="ACC-6")

        def requests(message):
            return [s.split("|")[4].split("^")[1] for s in message.split("\n") if s.startswith("OBR|")]

        self.assertEqual(["Automated Count"], requests(routine))
        self.assertEqual(["Automated Count", "Manual Count"], requests(manual))
        self.assertTrue(manual.startswith(routine))
        white_cells = {"764-1", "769-0", "714-6", "707-0", "737-7", "744-3", "747-6", "783-1", "749-2", "740-1",
                       "33831-9", "6746-2", "29261-5", "33840-0", "13599-6", "11000", "11001"}
        counted = sum(float(s.split("|")[5]) for s in manual[len(routine):].split("\n")
                      if s.startswith("OBX|") and s.split("|")[3].split("^")[0] in white_cells)
        self.assertEqual(100.0, counted)

    def test_an_unknown_fixture_is_refused(self):
        with self.assertRaises(fixture_messages.FixtureNotFound):
            fixture_messages.render("genexpert", "hivvl", "no-such-outcome", sample_id="X")
        with self.assertRaises(fixture_messages.FixtureNotFound):
            fixture_messages.render("../templates", "genexpert_astm", "x", sample_id="X")


class TestSimulateFixtureApi(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.httpd = HTTPServer(("127.0.0.1", 0), MockAPIHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=10)

    def setUp(self):
        template = patch.object(
            api, "_load_template",
            return_value={"fixtures": "genexpert", "protocol": {"type": "ASTM"}})
        template.start()
        self.addCleanup(template.stop)
        push = patch.object(api, "push_astm_to_destination", return_value=(True, None))
        self.mock_push = push.start()
        self.addCleanup(push.stop)

    def _post(self, path, body):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", path, body=json.dumps(body),
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        data = json.loads(response.read().decode("utf-8"))
        conn.close()
        return response.status, data

    def test_posting_a_fixture_pushes_the_rendered_message_to_the_destination(self):
        status, body = self._post("/simulate/fixture/genexpert_astm/hivvl/below-40", {
            "destination": "tcp://bridge:12001", "sample_id": "ACC-7", "sender_id": "GX-1",
            "patient": {"id": "MRN-9", "name": "Roe^Jane"},
            "instrument_codes": {"HIVVL": "HIVU"}})

        self.assertEqual(200, status, body)
        self.assertEqual(1, body["pushed"])
        pushed = self.mock_push.call_args[0][1]
        self.assertTrue(pushed.startswith("H|@^\\|URM-9h6IUTYA-05||GX-1^GeneXpert^1.0|"), pushed[:80])
        self.assertIn("O|1|ACC-7||^^^HIVU|", pushed)
        self.assertIn("P|1|||MRN-9|Roe^Jane|", pushed)

    def test_a_rerun_carries_the_message_time_it_is_given(self):
        status, body = self._post("/simulate/fixture/genexpert_astm/hivvl/control-quantified", {
            "destination": "tcp://bridge:12001", "sample_id": "QC-HIV-1",
            "message_time": "20261011083000"})

        self.assertEqual(200, status, body)
        header = self.mock_push.call_args[0][1].split("\n")[0]
        self.assertEqual("20261011083000", header.split("|")[13])

    def test_a_message_time_must_be_an_astm_timestamp(self):
        for value in ("2026-10-11", "20261011", "2026101108300x", "20261011083000|"):
            status, body = self._post("/simulate/fixture/genexpert_astm/hivvl/control-quantified", {
                "destination": "tcp://bridge:12001", "sample_id": "QC-HIV-1", "message_time": value})
            self.assertEqual(400, status, value)
            self.assertIn("message_time", body["error"])
        self.mock_push.assert_not_called()

    def test_a_fixture_needs_a_destination_and_a_sample_id(self):
        status, body = self._post("/simulate/fixture/genexpert_astm/hivvl/below-40",
                                  {"sample_id": "ACC-7"})
        self.assertEqual(400, status)
        status, body = self._post("/simulate/fixture/genexpert_astm/hivvl/below-40",
                                  {"destination": "tcp://bridge:12001"})
        self.assertEqual(400, status)

    def test_an_unknown_fixture_is_not_found(self):
        status, body = self._post("/simulate/fixture/genexpert_astm/hivvl/nonsense",
                                  {"destination": "tcp://bridge:12001", "sample_id": "A"})
        self.assertEqual(404, status)
        self.mock_push.assert_not_called()

    def test_a_fixture_route_takes_only_simple_names(self):
        for path in ("/simulate/fixture/..%2Ftemplates/hivvl/below-40",
                     "/simulate/fixture/genexpert_astm/hiv.vl/below-40",
                     "/simulate/fixture/genexpert_astm/hivvl/below..40"):
            with patch.object(api, "_load_template") as load:
                status, body = self._post(path, {"destination": "tcp://bridge:12001", "sample_id": "A"})
                self.assertEqual(400, status, path)
                load.assert_not_called()
        self.mock_push.assert_not_called()

    def test_a_value_that_would_split_an_astm_record_is_refused(self):
        for field, body in (
            ("sample_id", {"sample_id": "ACC|7"}),
            ("patient.id", {"sample_id": "ACC-7", "patient": {"id": "MRN\r9"}}),
            ("patient.name", {"sample_id": "ACC-7", "patient": {"name": "Roe|Jane"}}),
            ("instrument_codes.HIVVL", {"sample_id": "ACC-7", "instrument_codes": {"HIVVL": "HIV\nU"}}),
        ):
            status, response = self._post("/simulate/fixture/genexpert_astm/hivvl/below-40",
                                          {"destination": "tcp://bridge:12001", **body})
            self.assertEqual(400, status, field)
            self.assertIn(field, response["error"])
        self.mock_push.assert_not_called()

    def test_an_hl7_fixture_is_sent_over_mllp_as_the_instrument_names_itself(self):
        hl7_push = patch.object(api, "push_hl7_to_destination", return_value=(True, None))
        mock_hl7_push = hl7_push.start()
        self.addCleanup(hl7_push.stop)
        with patch.object(api, "_load_template",
                          return_value={"fixtures": "mindray-bc5380", "protocol": {"type": "HL7"}}):
            status, body = self._post("/simulate/fixture/mindray_bc5380_hl7/cbc/analysis-result", {
                "destination": "mllp://bridge:2575", "sample_id": "ACC-8", "sender_id": "BC-5380-2"})

        self.assertEqual(200, status, body)
        self.assertEqual("ACC-8", body["results"][0]["sample_id"])
        pushed = mock_hl7_push.call_args[0][1]
        self.assertNotIn("\n", pushed)
        segments = pushed.strip("\r").split("\r")
        self.assertTrue(segments[0].startswith("MSH|^~\\&|BC-5380-2|Mindray|"), segments[0])
        self.assertIn("OBR|1||ACC-8|00001^Automated Count^99MRC|", pushed)
        self.assertEqual("PID|1||^^^^MR||||19900804000000|Female", segments[1])
        self.mock_push.assert_not_called()

    def test_a_replay_only_template_refuses_to_generate_and_names_the_fixture_route(self):
        with patch.object(api, "_load_template", return_value={"fixtures": "genexpert"}):
            status, body = self._post("/simulate/astm/genexpert_astm",
                                      {"destination": "tcp://bridge:12001", "sample_id": "A"})
        self.assertEqual(400, status)
        self.assertIn("/simulate/fixture/genexpert_astm/", body["error"])
        self.mock_push.assert_not_called()


if __name__ == "__main__":
    unittest.main()
