"""Constanten."""
DOMAIN = "bulthuis_beveiliging"
BEHEER = "bulthuis-beheer"  # dit account mag alleen zichzelf aanpassen
MAX_FOUT = 5  # foute pogingen per account ...
SLOT = 15 * 60  # ... dan zoveel seconden op slot
OWNER = "Fasthillhouse"  # GitHub-account met de privé repo's bulthuis-dashboard en bulthuis-beveiliging
TOKEN = "github_token"  # sleutel die alleen mag lezen
AUTO = "auto_update"  # 's nachts (03:30) vanzelf bijwerken, met back-up
