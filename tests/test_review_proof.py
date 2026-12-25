import json
from pathlib import Path
import subprocess
import sys
import pytest

HEAD = 'a' * 40
BODY = '**Independent review: approve**\nReviewed head: ' + HEAD


def verdict(n=1, body=BODY, association='OWNER'):
    return dict(author_association=association, id=n, created_at='2026-01-02T00:00:00Z',
                user={'type':'User'}, body=body)


@pytest.mark.parametrize('pages,ok', [
    ([[]], False),
    ([[verdict()]], True),
    ([[verdict(association='NONE')]], False),
    ([[verdict(body=BODY[:-1])]], False),
    ([[verdict(body=BODY.replace(HEAD,'b'*40))]], False),
    ([[verdict()], [verdict(2, '**Independent review: changes**')]], False),
    ([[verdict()], [verdict(2, '**Independent review: approve**')]], False),
    ([[verdict(body=BODY.replace('approve','changes'))], [verdict(2)]], True),
])
def test_review_proof(pages, ok):
    script = Path(__file__).resolve().parents[1]/'bin/review-proof'
    result = subprocess.run([sys.executable,'-I','-B',str(script),HEAD],
                            input=json.dumps(pages), capture_output=True, text=True)
    assert (result.returncode == 0) == ok
