"""Response-shape normalization for services/image_gen.

The whole point of `_extract_image` is that OpenRouter has two image response
shapes and only one of them is documented. These tests pin both, plus the two
ways a render can come back with no picture in it.
"""
import base64

import pytest

from app.services import image_gen


# A 1x1 PNG — smallest thing that survives a real base64 round-trip.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
B64 = base64.b64encode(PNG).decode("ascii")


class TestExtractImage:
    def test_chat_completions_shape(self):
        """The shape actually observed from google/gemini-2.5-flash-image."""
        payload = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": None,
                    "images": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{B64}"}}
                    ],
                }
            }]
        }
        data, mime = image_gen._extract_image(payload)
        assert data == PNG
        assert mime == "image/png"

    def test_images_endpoint_shape(self):
        """The documented POST /api/v1/images shape — b64_json, no data: prefix."""
        payload = {"data": [{"b64_json": B64, "media_type": "image/webp"}]}
        data, mime = image_gen._extract_image(payload)
        assert data == PNG
        assert mime == "image/webp"

    def test_bare_base64_without_data_url_prefix(self):
        """Providers have been inconsistent about the data: prefix."""
        payload = {"choices": [{"message": {"images": [{"image_url": {"url": B64}}]}}]}
        data, mime = image_gen._extract_image(payload)
        assert data == PNG
        assert mime == "image/png"  # assumed when unprefixed

    def test_image_url_slot_as_plain_string(self):
        payload = {"choices": [{"message": {"images": [{"image_url": f"data:image/png;base64,{B64}"}]}}]}
        data, _ = image_gen._extract_image(payload)
        assert data == PNG

    def test_text_only_response_yields_nothing(self):
        payload = {"choices": [{"message": {"content": "I can't draw that.", "images": []}}]}
        assert image_gen._extract_image(payload) is None

    def test_empty_payload_yields_nothing(self):
        assert image_gen._extract_image({}) is None

    def test_undecodable_payload_yields_nothing(self):
        payload = {"choices": [{"message": {"images": [{"image_url": {"url": "data:image/png;base64,"}}]}}]}
        assert image_gen._extract_image(payload) is None


class TestRefusalText:
    def test_prefers_content(self):
        payload = {"choices": [{"message": {"content": "That request is not allowed."}}]}
        assert image_gen._refusal_text(payload) == "That request is not allowed."

    def test_falls_back_to_refusal_field(self):
        payload = {"choices": [{"message": {"content": None, "refusal": "policy"}}]}
        assert image_gen._refusal_text(payload) == "policy"

    def test_empty_when_nothing_to_say(self):
        assert image_gen._refusal_text({"choices": [{"message": {}}]}) == ""


class TestGenerate:
    async def test_empty_prompt_is_rejected_before_any_http(self, monkeypatch):
        monkeypatch.setattr(image_gen.settings, "openrouter_api_key", "sk-test")
        with pytest.raises(image_gen.ImageGenUnavailable, match="No prompt"):
            await image_gen.generate("   ")

    async def test_missing_key_is_rejected(self, monkeypatch):
        monkeypatch.setattr(image_gen.settings, "openrouter_api_key", "")
        with pytest.raises(image_gen.ImageGenUnavailable, match="not configured"):
            await image_gen.generate("a cat")

    async def test_refusal_surfaces_the_models_own_words(self, monkeypatch):
        """A model that answers in prose must not look like a generic failure."""
        monkeypatch.setattr(image_gen.settings, "openrouter_api_key", "sk-test")

        class _Resp:
            status_code = 200

            @staticmethod
            def json():
                return {"choices": [{"message": {"content": "I won't draw that."}}]}

        class _Client:
            async def post(self, *a, **k):
                return _Resp()

        with pytest.raises(image_gen.ImageGenUnavailable, match="I won't draw that."):
            await image_gen.generate("something", client=_Client())

    async def test_success_returns_bytes_ext_and_usage(self, monkeypatch):
        monkeypatch.setattr(image_gen.settings, "openrouter_api_key", "sk-test")

        class _Resp:
            status_code = 200

            @staticmethod
            def json():
                return {
                    "model": "google/gemini-2.5-flash-image",
                    "choices": [{"message": {"images": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{B64}"}}
                    ]}}],
                    "usage": {"prompt_tokens": 13, "completion_tokens": 1290},
                }

        class _Client:
            def __init__(self):
                self.body = None

            async def post(self, url, json=None, **k):
                self.body = json
                return _Resp()

        client = _Client()
        got = await image_gen.generate("a diagram", client=client)

        assert got.data == PNG
        assert got.ext == ".png"
        assert got.model == "google/gemini-2.5-flash-image"
        assert got.usage["completion_tokens"] == 1290
        # The modalities field is what makes an image come back at all.
        assert client.body["modalities"] == ["image", "text"]

    async def test_oversized_render_is_refused(self, monkeypatch):
        monkeypatch.setattr(image_gen.settings, "openrouter_api_key", "sk-test")
        monkeypatch.setattr(image_gen.settings, "image_gen_max_bytes", 1)

        class _Resp:
            status_code = 200

            @staticmethod
            def json():
                return {"choices": [{"message": {"images": [
                    {"image_url": {"url": f"data:image/png;base64,{B64}"}}
                ]}}]}

        class _Client:
            async def post(self, *a, **k):
                return _Resp()

        with pytest.raises(image_gen.ImageGenUnavailable, match="over the"):
            await image_gen.generate("x", client=_Client())

    async def test_payment_required_is_an_account_level_failure(self, monkeypatch):
        monkeypatch.setattr(image_gen.settings, "openrouter_api_key", "sk-test")

        class _Resp:
            status_code = 402

        class _Client:
            async def post(self, *a, **k):
                return _Resp()

        with pytest.raises(image_gen.ImageGenUnavailable, match="out of credits"):
            await image_gen.generate("x", client=_Client())
