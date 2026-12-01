"""Offline test of the original metadata -> Notion property conversion.
Mock API responses only; no network connection or credentials required.
"""
import json
from unittest.mock import patch
import add_doi_to_notion as app

class MockResponse:
    def raise_for_status(self): pass
    def json(self):
        return {'message': {'title': ['Example research article (fictional)'],
            'author': [{'given':'Demo','family':'Author'}],
            'container-title': ['Example Journal'], 'published-print': {'date-parts': [[2025]]},
            'DOI':'10.0000/demo', 'publisher':'Example Publisher'}}

schema = {k: {'type': v} for k, v in {'Title':'title','Authors':'multi_select','Year':'number','Journal':'rich_text','DOI':'rich_text','Publisher':'rich_text'}.items()}
if __name__ == '__main__':
    with patch.object(app.requests, 'get', return_value=MockResponse()), patch.object(app, 'get_notion_database_schema', return_value=schema):
        result = app.build_notion_properties(app.fetch_bibtex_data('10.0000/demo'))
        assert result['Title']['title'][0]['text']['content'] == 'Example research article (fictional)'
        assert result['Year']['number'] == 2025
        print('\n--- Mock Notion API payload ---')
        print(json.dumps(result, ensure_ascii=False, indent=2))
