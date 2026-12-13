from datetime import date, timedelta

from fastapi.testclient import TestClient
from pytest import MonkeyPatch

from app import main


def test_create_and_list_dream(client: TestClient) -> None:
    created = client.post(
        "/dreams",
        json={
            "dream_date": "2026-12-13",
            "title": "Mor koridor",
            "content": "Uzun bir koridorda yürüdüğümü hatırlıyorum.",
            "clarity": 4,
            "positivity": 5,
        },
    )

    assert created.status_code == 201
    assert created.json()["title"] == "Mor koridor"
    assert created.json()["clarity"] == 4
    assert created.json()["positivity"] == 5

    listed = client.get("/dreams")
    assert listed.status_code == 200
    assert len(listed.json()) == 1
    assert listed.json()[0]["content"] == "Uzun bir koridorda yürüdüğümü hatırlıyorum."


def test_dream_keeps_lucid_status_tags_and_image(client: TestClient) -> None:
    created = client.post(
        "/dreams",
        json={
            "content": "Bir gölün üstünde uçuyorum.",
            "clarity": 5,
            "positivity": 4,
            "lucid": True,
            "tags": ["uçmak", "su"],
        },
    )
    dream_id = created.json()["id"]

    image_response = client.post(
        f"/dreams/{dream_id}/image",
        json={"image_data": "data:image/png;base64,ZmFrZS1pbWFnZS1kYXRh"},
    )

    assert image_response.status_code == 200
    assert image_response.json()["lucid"] is True
    assert image_response.json()["tags"] == ["uçmak", "su"]
    assert image_response.json()["image_data"].startswith("data:image/png")


def test_dream_summary_reports_current_streak(client: TestClient) -> None:
    for offset in (2, 1, 0):
        client.post(
            "/dreams",
            json={
                "dream_date": (date.today() - timedelta(days=offset)).isoformat(),
                "content": f"Rüya {offset}",
                "clarity": 3,
                "positivity": 3,
            },
        )

    response = client.get("/dreams/summary")

    assert response.status_code == 200
    assert response.json() == {"current_streak": 3, "longest_streak": 3}


def test_dream_ratings_must_be_between_one_and_five(client: TestClient) -> None:
    response = client.post(
        "/dreams",
        json={
            "content": "Bir rüya.",
            "clarity": 6,
            "positivity": 0,
        },
    )

    assert response.status_code == 422


def test_visualize_dream_returns_image_data(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    created = client.post(
        "/dreams",
        json={"content": "Bir yıldız denizinde yüzüyorum.", "clarity": 5, "positivity": 5},
    )
    dream_id = created.json()["id"]
    monkeypatch.setattr(main, "read_openai_api_key", lambda: "test-key")
    monkeypatch.setattr(main, "generate_dream_image", lambda dream: "data:image/png;base64,ZmFrZQ==")

    response = client.post(f"/dreams/{dream_id}/visualize")

    assert response.status_code == 200
    assert response.json() == {
        "mode": "image",
        "image_data": "data:image/png;base64,ZmFrZQ==",
    }


def test_visualize_dream_without_api_key_returns_prompt(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    created = client.post(
        "/dreams",
        json={"content": "Sakin bir gölün üzerinde ay ışığı vardı.", "clarity": 4, "positivity": 5},
    )
    dream_id = created.json()["id"]
    monkeypatch.setattr(main, "read_openai_api_key", lambda: None)

    response = client.post(f"/dreams/{dream_id}/visualize")

    assert response.status_code == 200
    assert response.json()["mode"] == "demo"
    assert "Sakin bir gölün üzerinde ay ışığı vardı." in response.json()["prompt"]
