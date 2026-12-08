from __future__ import annotations

import math
from typing import Dict, Optional, Tuple


# Curated coordinates (lat, lon) and local travel intelligence for common cities
CITY_GUIDE: Dict[str, dict] = {
    "delhi": {
        "lat": 28.6139,
        "lon": 77.2090,
        "places": ["Humayun's Tomb", "Qutub Minar", "Old Delhi Chandni Chowk"],
        "food": ["Chole Bhature", "Paranthe Wali Gali", "Butter Chicken"],
    },
    "new delhi": {
        "lat": 28.6139,
        "lon": 77.2090,
        "places": ["India Gate", "Lodhi Gardens", "Red Fort"],
        "food": ["Chole Bhature", "Kebabs at Karim's", "Jalebi"],
    },
    "jaipur": {
        "lat": 26.9124,
        "lon": 75.7873,
        "places": ["Amber Fort", "Hawa Mahal", "Nahargarh Sunset Point"],
        "food": ["Dal Baati Churma", "Pyaaz Kachori", "Lassi at MI Road"],
    },
    "ajmer": {
        "lat": 26.4499,
        "lon": 74.6399,
        "places": ["Ajmer Sharif Dargah", "Ana Sagar Lake", "Adhai Din Ka Jhonpra"],
        "food": ["Kadhi Kachori", "Sohan Halwa", "Malai Lassi"],
    },
    "pushkar": {
        "lat": 26.4897,
        "lon": 74.5511,
        "places": ["Pushkar Lake & Ghats", "Brahma Temple", "Savitri Hill Ropeway"],
        "food": ["Malpua", "Falafel Wraps", "Dal Baati"],
    },
    "udaipur": {
        "lat": 24.5854,
        "lon": 73.7125,
        "places": ["City Palace", "Lake Pichola Boat Ride", "Sajjangarh Monsoon Palace"],
        "food": ["Gatte ki Sabzi", "Mirchi Bada", "Kachori & Ghevar"],
    },
    "jodhpur": {
        "lat": 26.2389,
        "lon": 73.0243,
        "places": ["Mehrangarh Fort", "Jaswant Thada", "Clock Tower Market"],
        "food": ["Makhaniya Lassi", "Mirchi Vada", "Mawa Kachori"],
    },
    "patna": {
        "lat": 25.5941,
        "lon": 85.1376,
        "places": ["Golghar", "Patna Sahib", "Sabhyata Dwar & Riverfront"],
        "food": ["Litti Chokha", "Khaja", "Tilkut"],
    },
    "goa": {
        "lat": 15.2993,
        "lon": 74.1240,
        "places": ["Chapora Fort", "Fontainhas Latin Quarter", "Palolem Beach"],
        "food": ["Goan Fish Curry", "Bebinca", "Prawn Balchao"],
    },
    "manali": {
        "lat": 32.2432,
        "lon": 77.1892,
        "places": ["Solang Valley", "Old Manali", "Hadimba Devi Temple"],
        "food": ["Siddu", "Trout Fish", "Tibetan Thukpa"],
    },
    "rishikesh": {
        "lat": 30.0869,
        "lon": 78.2676,
        "places": ["Laxman Jhula", "Triveni Ghat Aarti", "Neer Garh Waterfall"],
        "food": ["Aloo Puri", "Ayurvedic Herbal Tea", "Cafe Woodfire Pizza"],
    },
    "varanasi": {
        "lat": 25.3176,
        "lon": 82.9739,
        "places": ["Dashashwamedh Ghat", "Kashi Vishwanath", "Sarnath"],
        "food": ["Banarasi Paan", "Tamatar Chaat", "Malaiyo"],
    },
    "mumbai": {
        "lat": 19.0760,
        "lon": 72.8777,
        "places": ["Marine Drive", "Gateway of India", "Bandra Fort"],
        "food": ["Vada Pav", "Pav Bhaji", "Bombil Fry"],
    },
    "bengaluru": {
        "lat": 12.9716,
        "lon": 77.5946,
        "places": ["Cubbon Park", "Lalbagh", "Church Street"],
        "food": ["Masala Dosa", "Filter Coffee", "Bisi Bele Bath"],
    },
}

# Average realistic speed in km/h + overhead minutes per mode
MODE_SPEEDS = {
    "flight": (650.0, 90),
    "train": (62.0, 20),
    "car": (52.0, 10),
    "bus": (44.0, 15),
    "bike": (40.0, 5),
    "walking": (4.5, 0),
}


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def get_city_info(city_name: str) -> dict:
    key = city_name.strip().lower()
    if key in CITY_GUIDE:
        return CITY_GUIDE[key]
    for k, val in CITY_GUIDE.items():
        if k in key or key in k:
            return val
    return {
        "lat": None,
        "lon": None,
        "places": [f"{city_name} Old Town", f"{city_name} Central Market", "Local Viewpoint"],
        "food": ["Regional Thali", "Street Chaat", "Local Tea & Snacks"],
    }


def estimate_leg_travel(origin_name: str, dest_name: str, mode: str) -> dict:
    o = get_city_info(origin_name)
    d = get_city_info(dest_name)
    speed, overhead_min = MODE_SPEEDS.get(mode, (50.0, 10))

    if o["lat"] is not None and d["lat"] is not None:
        # Road/rail detour factor ~1.22x straight-line except flights
        factor = 1.0 if mode == "flight" else 1.22
        dist_km = round(_haversine_km(o["lat"], o["lon"], d["lat"], d["lon"]) * factor)
        total_min = max(10, round((dist_km / speed) * 60 + overhead_min))
    else:
        dist_km = None
        total_min = {"flight": 95, "train": 180, "car": 150, "bus": 195, "bike": 165, "walking": 45}.get(mode, 120)

    hours = total_min // 60
    mins = total_min % 60
    duration_label = f"{hours}h {mins}m" if hours > 0 else f"{mins}m"
    return {
        "distance_km": dist_km,
        "estimated_minutes": total_min,
        "duration_label": duration_label,
    }
