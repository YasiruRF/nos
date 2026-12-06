from launch._base import Substitution, normalize_to_list_of_substitutions


class FindPackageShare(Substitution):
    def __init__(self, package):
        self.package = normalize_to_list_of_substitutions(package)


class FindPackagePrefix(Substitution):
    def __init__(self, package):
        self.package = normalize_to_list_of_substitutions(package)
