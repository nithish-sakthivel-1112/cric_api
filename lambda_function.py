import os
import json
import re
import urllib.request
import urllib.error
import boto3

from typing import Any, Dict, List, Optional

# -------- Helpers --------

def _infer_team_from_inning(inning: str) -> Optional[str]:
    """
    Extract team name from strings like:
      'South Africa Inning 1' or 'India A Women Inning 2'
    """
    if not inning:
        return None
    m = re.match(r"^(.*?)\s+Inning\b", inning.strip(), flags=re.IGNORECASE)
    return m.group(1).strip() if m else None

def _pick_current_batting(score_list: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Heuristic: treat the last entry in 'score' as the current batting side.
    Adjust if your provider orders differently.
    """
    if not score_list:
        return None
    return score_list[-1]

def format_match_item(match: Dict[str, Any]) -> Dict[str, Any]:
    """
    Reduce a single match object to:
      {
        "teams": [teamA, teamB],
        "format": "t20"/"odi"/"test"/...,
        "currentBatting": {
            "team": "...",
            "runs": int,
            "wickets": int,
            "overs": float|int|str,
            "inning": "Team Inning N"
        } | None
      }
    """
    current = _pick_current_batting(match.get("score", []))
    current_batting = None

    if current:
        current_batting = {
            "team": _infer_team_from_inning(current.get("inning", "")),
            "runs": current.get("r"),
            "wickets": current.get("w"),
            "overs": current.get("o"),
            "inning": current.get("inning"),
        }

    return {
        "teams": match.get("teams", []),
        "format": match.get("matchType"),
        "currentBatting": current_batting,
    }

def transform_response(api_resp: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Map the full API response to the minimal list of matches."""
    return [format_match_item(m) for m in api_resp.get("data", [])]

# -------- Lambda Handler --------

def lambda_handler(event, context):
    """
    Env vars expected:
      CRICKET_API_URL   -> full URL to hit (e.g., https://example/api/matches?apikey=...)
                           or base URL without key if you use header (see below).
      CRICKET_API_KEY   -> optional; appended as &apikey=... if not already in URL.
      SNS_TOPIC_ARN     -> optional; if set, publish the reduced JSON to SNS.
    """
    api_url = os.getenv("CRICKET_API_URL")
    api_key = os.getenv("CRICKET_API_KEY")
    sns_topic_arn = os.getenv("SNS_TOPIC_ARN")

    if not api_url:
        return {"statusCode": 500, "body": "CRICKET_API_URL not set"}

    # Append ?apikey=... if the URL doesn’t already include it and an API key is provided.
    if api_key and "apikey=" not in api_url.lower():
        sep = "&" if "?" in api_url else "?"
        api_url = f"{api_url}{sep}apikey={api_key}"

    try:
        req = urllib.request.Request(api_url)
        # If your provider wants the API key in a header instead, uncomment:
        # if api_key:
        #     req.add_header("apikey", api_key)

        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = resp.read().decode("utf-8")
            raw = json.loads(payload)

    except urllib.error.HTTPError as e:
        print(f"HTTPError {e.code}: {e.reason}")
        return {"statusCode": e.code, "body": f"HTTP error: {e.reason}"}
    except urllib.error.URLError as e:
        print(f"URLError: {e.reason}")
        return {"statusCode": 502, "body": f"Network error: {e.reason}"}
    except Exception as e:
        print(f"Unexpected error: {e}")
        return {"statusCode": 500, "body": "Unexpected error while fetching data"}

    # Transform to minimal JSON
    minimal = transform_response(raw)
    minimal_json = json.dumps(minimal, ensure_ascii=False)

    # Optionally publish to SNS
    if sns_topic_arn:
        try:
            sns = boto3.client("sns")
            sns.publish(
                TopicArn=sns_topic_arn,
                Message=minimal_json,
                Subject="Cricket Match Snapshot",
            )
            print("Published to SNS.")
        except Exception as e:
            print(f"SNS publish error: {e}")
            # Don’t fail the whole invocation if SNS publish fails
            return {
                "statusCode": 207,
                "body": json.dumps({"data": minimal, "sns": "publish_failed"})
            }

    return {
        "statusCode": 200,
        "body": minimal_json,
        "headers": {"Content-Type": "application/json"},
    }

# ---- Local test scaffold (remove in Lambda) ----
if __name__ == "__main__":
    # Paste your sample into RAW_SAMPLE to test locally
    RAW_SAMPLE = { "apikey": "0d34f3b5-7b16-4f63-94a0-6aa12384e1d5", "data": [ { "id": "4355b7d6-a4c3-43ed-8d40-be17be45f598", "name": "Australia A Women vs India A Women, Only unofficial Test", "matchType": "t20", "status": "Day 2: 3rd Session - Australia A Women trail by 164 runs", "venue": "Allan Border Field, Brisbane", "date": "2025-08-20", "dateTimeGMT": "2025-08-20T23:30:00", "teams": [ "Australia A Women", "India A Women" ], "teamInfo": [ { "name": "Australia A Women", "img": "https://h.cricapi.com/img/icon512.png" }, { "name": "India A Women", "shortname": "IND-A", "img": "https://g.cricapi.com/iapi/3151-638049769196782817.webp?w=48" } ], "score": [ { "r": 299, "w": 10, "o": 89.1, "inning": "India A Women Inning 1" }, { "r": 135, "w": 5, "o": 38, "inning": "Australia A Women Inning 1" } ], "series_id": "378163db-013e-4feb-9929-a7dd4d8c6b09", "fantasyEnabled": True, "bbbEnabled": True, "hasSquad": True, "matchStarted": True, "matchEnded": False }, { "id": "a6a1d392-e2f0-4008-a470-064719f8b84f", "name": "Australia vs South Africa, 2nd ODI", "matchType": "odi", "status": "South Africa opt to bat", "venue": "Great Barrier Reef Arena, Mackay", "date": "2025-08-22", "dateTimeGMT": "2025-08-22T04:30:00", "teams": [ "Australia", "South Africa" ], "teamInfo": [ { "name": "Australia", "shortname": "AUS", "img": "https://g.cricapi.com/iapi/6-637877070670541994.webp?w=48" }, { "name": "South Africa", "shortname": "RSA", "img": "https://g.cricapi.com/iapi/82-637877071839088912.webp?w=48" } ], "score": [ { "r": 168, "w": 3, "o": 29, "inning": "South Africa Inning 1" } ], "series_id": "0b0eaa97-5d1d-4a59-af58-99ea72bb3245", "fantasyEnabled": True, "bbbEnabled": True, "hasSquad": True, "matchStarted": True, "matchEnded": False } ], "status": "success", "info": { "hitsToday": 24, "hitsUsed": 1, "hitsLimit": 100, "credits": 0, "server": 8, "offsetRows": 0, "totalRows": 2, "queryTime": 18.2826, "s": 0, "cache": 0 } }
    print(json.dumps(transform_response(RAW_SAMPLE), indent=2, ensure_ascii=False))
