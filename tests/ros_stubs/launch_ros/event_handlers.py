class OnStateTransition:
    def __init__(self, *, target_lifecycle_node=None, start_state=None, goal_state=None,
                 entities=None, **kwargs):
        self.entities = entities
