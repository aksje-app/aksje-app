"""Conservative, one-parameter test ranges for the current production Champion."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class Parameter:
    label: str
    step: float
    bound: float
    required: str

    def candidates(self, current):
        if type(current) not in {float, int} or not isfinite(current):
            return []
        values = [round(current + factor * self.step, 6) for factor in (1, 2)]
        return [type(current)(value) for value in values
                if (value <= self.bound if self.step > 0 else value >= self.bound)]


ENTRY = 'Tidsriktige beslutningsscore, avviste kandidater og utførbare kurser'
EXIT = 'Komplett kursbane for beholdninger, salgsbeslutninger og bokførte kostnader'
CAPITAL = 'Felles porteføljeforløp med kontanter, priser, valutakurser og ordreledger'
PARAMETERS = {
    'minimum_investment_score': Parameter('Minste investeringsscore', 1, 100, ENTRY),
    'minimum_data_quality': Parameter('Minste datakvalitet', 2, 100, ENTRY),
    'maximum_risk_score': Parameter('Maksimal risikoscore', -2, 0, ENTRY),
    'stop_loss_pct': Parameter('Stop-loss (%)', -.25, .1, EXIT),
    'trailing_stop_pct': Parameter('Trailing stop (%)', -.25, .1, EXIT),
    'take_profit_pct': Parameter('Take-profit (%)', -1, .1, EXIT),
    'score_exit_threshold': Parameter('Salgsterskel', 1, 100, EXIT),
    'maximum_position_pct': Parameter('Maksimal posisjonsstørrelse (%)', -.25, .1, CAPITAL),
    'maximum_sector_pct': Parameter('Maksimal sektoreksponering (%)', -1, 1, CAPITAL),
    'maximum_open_positions': Parameter('Maksimalt antall åpne posisjoner', -1, 1, CAPITAL),
    'reserve_cash_pct': Parameter('Kapitalreserve (%)', 1, 95, CAPITAL),
    'maximum_drawdown_pct': Parameter('Maksimalt verdifall (%)', -.5, .5, CAPITAL),
    'daily_loss_limit_pct': Parameter('Daglig tapsgrense (%)', -.25, .1, CAPITAL),
    'reentry_cooldown_days': Parameter('Ventetid før gjenkjøp', 1, 30, EXIT),
    'stagnation_days': Parameter('Dager før stagnasjonsvurdering', 1, 30, EXIT),
    'stagnation_band_pct': Parameter('Stagnasjonsbånd (%)', -.25, .25, EXIT),
    'cash_review_days': Parameter('Dager før kontantvurdering', 1, 30, EXIT),
    'cash_review_max_return_pct': Parameter('Avkastningsgrense for kontantvurdering (%)', -.25, .25, EXIT),
}
UPSTREAM = {
    'trend_momentum': ('Trend og momentum', 'Historiske point-in-time signaler før filtrering og et versjonert scoreresultat for hver variant'),
    'strategy_weights': ('Strategivekter', 'Versjonert, repeterbar kombinering av komplette råsignaler før kandidatutvalg'),
    'market_sector': ('Markeds- og sektortilpasning', 'Historisk univers med avnoteringer, indeks, medlemskap, sektorklassifisering og aktive markedsregler'),
    'entry_exit_rules': ('Alternative inngangs- og exitregler', 'Versjonerte regelvarianter og komplett kursbane med intradagutførelse'),
    'super_portfolio': ('Superporteføljens gevinstsikring og rangering', 'Kvalifisert Superportefølje-adapter med dokumenterte NOK-kostnader og fullstendige kandidater'),
}
