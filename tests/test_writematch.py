"""
The write request a parked call carries out (``pptmstr.writematch``).
"""

from __future__ import annotations

from pptmstr import writematch
from pptmstr.channels.records import WriteRequest
from pptmstr.model import Concern, ConcernState


def _request(cid: str, text: str, target: str = "slack #deploys") -> Concern:
    return Concern(
        cid,
        ("hub", None),
        ("hands", None),
        "please post",
        "body",
        posted_at=1.0,
        state=ConcernState.DELIVERED,
        delivered_at=2.0,
        channel="deploys",
        link="k1",
        write=WriteRequest(target, text, "PR 12 merged", "at the gate"),
    )


def test_a_call_carries_a_request_out_only_when_its_text_is_in_the_call_byte_for_byte() -> None:
    """
    The property: nothing but the request's text, byte for byte, makes a call carry it out.
    """
    post = _request("c-000000000001", "Merged PR 12 :tada:")
    other = _request("c-000000000002", "Rolled back staging", target="slack #ops")

    assert writematch.write_match([], {"text": "anything"}) is None
    found = writematch.write_match(
        [other, post], {"channel": "#deploys", "text": "Merged PR 12 :tada:"}
    )
    assert found == writematch.CarriesOut(post)
    # In a command line too, as long as it is there whole.
    bash = {"command": "gh pr comment 12 --body 'Merged PR 12 :tada:'"}
    assert writematch.write_match([post], bash) == writematch.CarriesOut(post)
    # One character off -- a trailing space dropped, a case changed -- is not the text.
    near = writematch.write_match([post], {"text": "Merged PR 12 :TADA:"})
    assert isinstance(near, writematch.DiffersFrom) and near.request is post
    assert "-Merged PR 12 :tada:" in near.diff and "+Merged PR 12 :TADA:" in near.diff
    # A file the call posts from is a path, not the text, and matches nothing; nor
    # does an approver, a target or a request id written into the call.
    from_file = {"command": "gh pr comment 12 --body-file /tmp/post.md"}
    assert writematch.write_match([post], from_file) == writematch.CarriesNone()
    named = {"text": "carries out c-000000000001, approved at the gate, slack #deploys"}
    assert writematch.write_match([post], named) == writematch.CarriesNone()
