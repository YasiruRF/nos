from ._base import normalize_to_list_of_substitutions


class PythonLaunchDescriptionSource:
    def __init__(self, launch_file_path):
        self.location = normalize_to_list_of_substitutions(launch_file_path)
