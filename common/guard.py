"""Spend cap + rate limit for a PUBLIC demo (so a stranger can't run up the bill).

    g = Guard("runs/spend.json", day_cap_usd=1.0, per_min=6, per_day_ip=40)
    ok, why = g.allow(ip)      # before the model call
    g.spent(usd)               # after it
"""
import json, os, threading, time


class Guard:
    def __init__(self, path, day_cap_usd=1.0, per_min=6, per_day_ip=40):
        self.path, self.cap, self.per_min, self.per_day_ip = path, day_cap_usd, per_min, per_day_ip
        self.lock, self.hits = threading.Lock(), {}

    def _day(self):
        return time.strftime("%Y-%m-%d", time.gmtime())

    def _load(self):
        try:
            d = json.load(open(self.path))
        except (OSError, ValueError):
            d = {}
        if d.get("day") != self._day():
            d = {"day": self._day(), "usd": 0.0, "ips": {}}
        return d

    def _save(self, d):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        tmp = self.path + ".tmp"
        json.dump(d, open(tmp, "w"))
        os.replace(tmp, self.path)

    def allow(self, ip, now=None):
        now = now or time.time()
        with self.lock:
            d = self._load()
            if d["usd"] >= self.cap:
                return False, "daily demo budget used up (resets 00:00 UTC)"
            if d["ips"].get(ip, 0) >= self.per_day_ip:
                return False, "too many questions from this address today"
            recent = [t for t in self.hits.get(ip, []) if now - t < 60]
            if len(recent) >= self.per_min:
                return False, "slow down - %d questions a minute max" % self.per_min
            recent.append(now)
            self.hits[ip] = recent
            d["ips"][ip] = d["ips"].get(ip, 0) + 1
            self._save(d)
            return True, ""

    def spent(self, usd):
        with self.lock:
            d = self._load()
            d["usd"] = round(d["usd"] + (usd or 0), 6)
            self._save(d)
            return d["usd"]
