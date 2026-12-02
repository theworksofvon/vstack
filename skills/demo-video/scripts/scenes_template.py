"""The scenes of this demo. Run: demo.py record <slug>"""
from kit import card, scene, skip

APP = "http://localhost:3000"

card("00", kicker="Product name", title="The problem, in <em>1 line</em>.", sub="What the viewer will see.", seconds=5)


@scene("01", "What this scene shows")
def first(d):
    d.goto(APP)
    button = d.page.get_by_role("button", name="New")
    d.ring(button, zoom=1.3)
    d.click(button)
    d.focus(d.page.get_by_role("dialog"), zoom=1.2)
    d.type("Example")
    d.wait(1.0)
