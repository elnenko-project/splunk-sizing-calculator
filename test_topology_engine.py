"""
test_topology_engine.py
=======================
Tests for the architecture recommendation engine. pytest -v
"""

import pytest

from topology_engine import (
    ArchitectureRequirements, recommend_architecture,
)
import references as R


# --------------------------------------------------------------------------
# Lookup table
# --------------------------------------------------------------------------
def test_lookup_table_known_cells():
    # Values from the reference table (reworded slide 64)
    assert R.lookup_architecture_table(1.5, 3) == (0, 1, True)      # <2GB, <4u
    assert R.lookup_architecture_table(500, 10) == (1, 3, True)     # 300-600, <=16
    assert R.lookup_architecture_table(3000, 48) == (3, 21, True)   # 2-3TB, <=48


def test_lookup_table_out_of_bounds():
    sh, idx, ok = R.lookup_architecture_table(5000, 60)
    assert ok is False
    assert sh is None and idx is None


# --------------------------------------------------------------------------
# Topology choice
# --------------------------------------------------------------------------
def test_topology_single_instance():
    req = ArchitectureRequirements(
        daily_volume_gb=100, total_users=4, concurrent_searches=2,
        needs_ha_indexing=False, needs_ha_search=False, num_sites=1)
    res = recommend_architecture(req)
    assert res.topology.code == "S1"
    assert res.topology.multisite is False
    # Combined instance: no dedicated SH
    assert res.sizing.chosen_sh == 0


def test_topology_distributed_no_cluster():
    # Large volume, many users, but NO data HA requested
    req = ArchitectureRequirements(
        daily_volume_gb=800, total_users=20, concurrent_searches=5,
        needs_ha_indexing=False, needs_ha_search=False, num_sites=1)
    res = recommend_architecture(req)
    assert res.topology.code == "D1"
    assert res.topology.clustered_indexers is False


def test_topology_cluster_single_site():
    req = ArchitectureRequirements(
        daily_volume_gb=500, total_users=10, concurrent_searches=5,
        needs_ha_indexing=True, needs_ha_search=False, num_sites=1)
    res = recommend_architecture(req)
    assert res.topology.code == "C1"
    assert res.topology.clustered_indexers is True
    assert res.topology.search_head_cluster is False


def test_topology_cluster_with_shc_es():
    req = ArchitectureRequirements(
        daily_volume_gb=800, total_users=20, concurrent_searches=12,
        needs_ha_indexing=True, use_es=True, num_sites=1)
    res = recommend_architecture(req)
    assert res.topology.code == "C3"
    assert res.topology.search_head_cluster is True


def test_topology_multisite():
    req = ArchitectureRequirements(
        daily_volume_gb=2000, total_users=40, concurrent_searches=20,
        needs_ha_indexing=True, needs_dr_multisite=True, num_sites=2)
    res = recommend_architecture(req)
    assert res.topology.code == "M1"
    assert res.topology.multisite is True


# --------------------------------------------------------------------------
# Components
# --------------------------------------------------------------------------
def test_cluster_has_cluster_manager():
    req = ArchitectureRequirements(
        daily_volume_gb=500, needs_ha_indexing=True, num_sites=1)
    res = recommend_architecture(req)
    roles = [c.role for c in res.components]
    assert any("Cluster Manager" in r for r in roles)
    assert any("License Manager" in r for r in roles)


def test_single_instance_minimal_components():
    req = ArchitectureRequirements(
        daily_volume_gb=50, total_users=3, needs_ha_indexing=False,
        needs_ha_search=False, num_sites=1)
    res = recommend_architecture(req)
    # S1: a single component (combined instance), no CM/LM/MC
    roles = [c.role for c in res.components]
    assert not any("Cluster Manager" in r for r in roles)
    assert not any("Search Head" in r for r in roles)


def test_shc_has_deployer():
    req = ArchitectureRequirements(
        daily_volume_gb=800, needs_ha_indexing=True, needs_ha_search=True,
        use_es=True, num_sites=1)
    res = recommend_architecture(req)
    roles = [c.role for c in res.components]
    assert any("SHC Deployer" in r for r in roles)


# --------------------------------------------------------------------------
# Suggested RF/SF
# --------------------------------------------------------------------------
def test_rf_sf_single_site():
    req = ArchitectureRequirements(
        daily_volume_gb=500, needs_ha_indexing=True, num_sites=1)
    res = recommend_architecture(req)
    assert res.suggested_rf == 3
    assert res.suggested_sf == 2
    assert res.suggested_rf_origin is None


def test_rf_sf_multisite_has_origin():
    req = ArchitectureRequirements(
        daily_volume_gb=2000, needs_dr_multisite=True, num_sites=2)
    res = recommend_architecture(req)
    assert res.suggested_rf_origin is not None
    assert res.suggested_sf_origin is not None
    assert res.suggested_rf >= 3


def test_no_cluster_rf_is_1():
    req = ArchitectureRequirements(
        daily_volume_gb=100, total_users=3, needs_ha_indexing=False,
        num_sites=1)
    res = recommend_architecture(req)
    assert res.suggested_rf == 1


# --------------------------------------------------------------------------
# Sizing: parametric honours cluster constraints
# --------------------------------------------------------------------------
def test_multisite_min_peers_per_site():
    req = ArchitectureRequirements(
        daily_volume_gb=200, needs_dr_multisite=True, num_sites=3,
        needs_ha_indexing=True)
    res = recommend_architecture(req)
    # 3 sites x 2 peers min = 6 indexers minimum
    assert res.sizing.chosen_idx >= 6


def test_es_picks_higher_profile_or_es():
    req = ArchitectureRequirements(
        daily_volume_gb=500, needs_ha_indexing=True, use_es=True, num_sites=1)
    res = recommend_architecture(req)
    idx_comp = next(c for c in res.components if "Indexer" in c.role)
    # ES profile (32 vCPU/32GB) or higher
    assert idx_comp.ram_gb_each >= 32


def test_virtualized_adds_note():
    req = ArchitectureRequirements(
        daily_volume_gb=500, needs_ha_indexing=True, virtualized=True,
        num_sites=1)
    res = recommend_architecture(req)
    idx_comp = next(c for c in res.components if "Indexer" in c.role)
    assert "irtualis" in idx_comp.rationale  # "Virtualised"


# --------------------------------------------------------------------------
# Sizing modes
# --------------------------------------------------------------------------
def test_sizing_mode_lookup():
    req = ArchitectureRequirements(
        daily_volume_gb=500, total_users=10, needs_ha_indexing=True,
        num_sites=1, sizing_mode="lookup")
    res = recommend_architecture(req)
    assert res.sizing.chosen_method == "lookup"


def test_sizing_mode_parametric():
    req = ArchitectureRequirements(
        daily_volume_gb=500, total_users=10, needs_ha_indexing=True,
        num_sites=1, sizing_mode="parametric")
    res = recommend_architecture(req)
    assert res.sizing.chosen_method == "parametric"


if __name__ == "__main__":
    import sys
    sys.exit(pytest.main([__file__, "-v"]))
