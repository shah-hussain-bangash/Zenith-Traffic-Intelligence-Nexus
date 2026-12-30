"""Provider parser and exact-period account isolation; no external calls."""
import unittest
from datetime import date
from unittest.mock import patch, Mock
from fastapi import HTTPException
from ztin.lead_intelligence import read_event


class LeadParser(unittest.TestCase):
    def test_provider_scope_and_counts(self):
        client=Mock()
        r=client.post.return_value
        r.status_code=200;r.is_success=True
        valid={"rowCount":1,"dimensionHeaders":[{"name":"eventName"}],"metricHeaders":[{"name":"eventCount"}],
               "rows":[{"dimensionValues":[{"value":"generate_lead"}],"metricValues":[{"value":"15"}]}]}
        r.json.return_value=valid
        def read(): return read_event(client,"fixture","https://example.org","123456",date(2025,1,1),date(2025,1,7))
        self.assertEqual(read(),("ready",15))
        filters=client.post.call_args.kwargs["json"]["dimensionFilter"]["andGroup"]["expressions"]
        self.assertEqual([x["filter"]["stringFilter"]["value"] for x in filters],["example.org","generate_lead"])
        r.json.return_value={"rowCount":0}
        self.assertEqual(read(),("no_data",None))
        r.json.return_value={**valid,"metadata":{"subjectToThresholding":True}}
        self.assertEqual(read(),("limited",None))
        r.json.return_value={**valid,"rowCount":2}
        with self.assertRaises(HTTPException):read()
        r.json.return_value={**valid,"rows":[{"dimensionValues":[{"value":"page_view"}],"metricValues":[{"value":"15"}]}]}
        with self.assertRaises(HTTPException):read()
        with patch.dict("os.environ",{"ZTIN_QA_GA4_PROPERTY_ID":"123456"}):
            with self.assertRaises(HTTPException):read()

