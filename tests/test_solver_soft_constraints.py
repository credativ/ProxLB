from proxlb.utils.config_parser import Config


def test_hard_affinity_defaults_true() -> None:
    cfg = Config.Solver()
    assert cfg.hard_affinity is True
    assert cfg.hard_anti_affinity is True


def test_hard_affinity_can_be_disabled() -> None:
    cfg = Config.Solver.model_validate({
        "hard_affinity": False,
        "hard_anti_affinity": False,
    })
    assert cfg.hard_affinity is False
    assert cfg.hard_anti_affinity is False


def test_hard_flags_independent() -> None:
    cfg = Config.Solver.model_validate({"hard_anti_affinity": False})
    assert cfg.hard_affinity is True
    assert cfg.hard_anti_affinity is False


def test_hard_flags_on_full_config() -> None:
    cfg = Config.model_validate({
        "proxmox_api": {"hosts": ["pve"], "user": "root@pam"},
        "solver": {
            "hard_affinity": False,
            "hard_anti_affinity": True,
        },
    })
    assert cfg.solver.hard_affinity is False
    assert cfg.solver.hard_anti_affinity is True
