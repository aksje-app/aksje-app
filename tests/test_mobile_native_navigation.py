from ui_library.shell import AREA_ROUTES, MAIN_ROUTES, MOBILE_ROUTES, render_shell

class Ctx:
    def __enter__(self): return self
    def __exit__(self,*args): return False

class Fake:
    def __init__(self, pressed=None):
        self.pressed=pressed
        self.session_state={}
        self.query_params={}
        self.blocks=[]
        self.reruns=0
        self.keys=[]
    def markdown(self,v,**kwargs): self.blocks.append(str(v))
    def container(self,**kwargs): return Ctx()
    def columns(self,n,**kwargs): return [Ctx() for _ in range(n)]
    def button(self,label,key=None,**kwargs):
        self.keys.append(key)
        clicked=key == self.pressed
        if clicked and kwargs.get('on_click'):
            kwargs['on_click'](*kwargs.get('args',()))
            self.reruns += 1  # Streamlit schedules the callback's run automatically
        return clicked
    def rerun(self): self.reruns += 1

def test_every_primary_mobile_target_changes_navigation():
    assert [item.slug for item in MOBILE_ROUTES] == [
        "overview", "market", "portfolio", "reports", "operations",
    ]
    for item in MAIN_ROUTES:
        st = Fake("aa_mobile_nav_" + item.slug)
        render_shell(st, "overview")
        assert st.query_params["aa_nav"] == item.target
        assert st.reruns == 1


def test_contextual_shortcuts_use_the_same_navigation_callback():
    for area, shortcuts in AREA_ROUTES.items():
        for item in shortcuts:
            st = Fake("aa_area_nav_" + item.slug)
            render_shell(st, area, {"is_admin": True})
            assert st.query_params["aa_nav"] == item.target
            assert st.reruns == 1


def test_database_shortcut_is_admin_only():
    for is_admin in (False, True):
        st = Fake()
        render_shell(st, "drift_center", {"is_admin": is_admin})
        assert ("aa_area_nav_database" in st.keys) == is_admin
