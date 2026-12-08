# Bulthuis Beveiliging

Integratie van Bulthuis Smart Home voor Home Assistant.

- **Gebruikers veilig beheren**: verwijderen alleen met het wachtwoord van die persoon, een vergeten wachtwoord herstellen met de tweestapscode van die persoon en een kwijtgeraakte tweestap uitzetten met het wachtwoord. Alles wordt op de server gecontroleerd; na 5 foute pogingen gaat het account een kwartier op slot.
- **Installeren en bijwerken van het Bulthuis-dashboard**: met een update-sleutel van Bulthuis haalt de integratie het dashboard op (kaarten, thema en indeling), zet het neer en meldt nieuwe versies bij Instellingen → Updates. Optioneel 's nachts vanzelf, met een back-up vooraf.

## Installeren
1. HACS → drie puntjes → **Aangepaste repository's** → `https://github.com/Fasthillhouse/bulthuis-beveiliging`, type **Integratie** → installeren.
2. Home Assistant herstarten.
3. Instellingen → Apparaten en diensten → **Integratie toevoegen** → **Bulthuis Beveiliging** → vul de update-sleutel in.
4. Het dashboard wordt vanzelf geïnstalleerd (Wallpanel in de zijbalk). Nodig: Home Assistant 2026.9 of nieuwer en Browser Mod (HACS).

Het dashboard zelf is niet openbaar; zonder update-sleutel installeert deze integratie alleen het gebruikersbeheer.
