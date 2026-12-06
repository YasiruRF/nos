class OnProcessStart:
    def __init__(self, *, target_action=None, on_start=None, **kwargs):
        self.target_action, self.on_start = target_action, on_start
