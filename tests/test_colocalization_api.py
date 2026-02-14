"""
Backend API tests for Coloc3D-STL Microscopy Colocalization Analysis
Tests: /api/upload/analyze endpoint with Costes' Significance Test
"""
import pytest
import requests
import os

BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')
SAMPLES_DIR = "/app/frontend/public/samples"


class TestHealthAndRoot:
    """Basic API health checks"""
    
    def test_root_endpoint(self):
        """Test root API endpoint returns correct message"""
        response = requests.get(f"{BASE_URL}/api/")
        assert response.status_code == 200
        data = response.json()
        assert "message" in data
        assert "Lumina" in data["message"] or "Colocalization" in data["message"]
        print(f"✓ Root endpoint working: {data['message']}")


class TestAnalyzeEndpoint:
    """Tests for /api/upload/analyze endpoint with Costes' Significance Test"""
    
    def test_analyze_3d_stack_returns_costes_p_value(self):
        """Test that analyze endpoint returns Costes' p-value and significance"""
        with open(f"{SAMPLES_DIR}/sample_red_3d.tif", "rb") as red_file, \
             open(f"{SAMPLES_DIR}/sample_green_3d.tif", "rb") as green_file:
            
            response = requests.post(
                f"{BASE_URL}/api/upload/analyze",
                files={
                    "red_channel": ("sample_red_3d.tif", red_file, "image/tiff"),
                    "green_channel": ("sample_green_3d.tif", green_file, "image/tiff")
                },
                data={
                    "threshold_method": "otsu",
                    "include_volumes": "false"
                }
            )
        
        assert response.status_code == 200, f"Expected 200, got {response.status_code}: {response.text}"
        data = response.json()
        
        # Verify success
        assert data.get("success") is True, "Analysis should succeed"
        
        # Verify metrics exist
        metrics = data.get("metrics")
        assert metrics is not None, "Metrics should be present"
        
        # Verify Costes' p-value is present
        assert "costes_p_value" in metrics, "costes_p_value should be in metrics"
        assert "costes_significant" in metrics, "costes_significant should be in metrics"
        
        # Verify Costes' p-value is a valid number
        costes_p = metrics["costes_p_value"]
        assert isinstance(costes_p, (int, float)), f"costes_p_value should be numeric, got {type(costes_p)}"
        assert 0 <= costes_p <= 1, f"p-value should be between 0 and 1, got {costes_p}"
        
        # Verify costes_significant is boolean
        costes_sig = metrics["costes_significant"]
        assert isinstance(costes_sig, bool), f"costes_significant should be boolean, got {type(costes_sig)}"
        
        # Verify significance interpretation is correct
        if costes_p < 0.05:
            assert costes_sig is True, f"p={costes_p} < 0.05 should be significant"
        else:
            assert costes_sig is False, f"p={costes_p} >= 0.05 should not be significant"
        
        print(f"✓ Costes' p-value: {costes_p}, Significant: {costes_sig}")
    
    def test_analyze_returns_all_standard_metrics(self):
        """Test that analyze endpoint returns all standard colocalization metrics"""
        with open(f"{SAMPLES_DIR}/sample_red_3d.tif", "rb") as red_file, \
             open(f"{SAMPLES_DIR}/sample_green_3d.tif", "rb") as green_file:
            
            response = requests.post(
                f"{BASE_URL}/api/upload/analyze",
                files={
                    "red_channel": ("sample_red_3d.tif", red_file, "image/tiff"),
                    "green_channel": ("sample_green_3d.tif", green_file, "image/tiff")
                },
                data={
                    "threshold_method": "otsu",
                    "include_volumes": "false"
                }
            )
        
        assert response.status_code == 200
        data = response.json()
        metrics = data.get("metrics", {})
        
        # Required standard metrics
        required_metrics = [
            "pearson_r", "manders_m1", "manders_m2",
            "fraction_coloc_red", "fraction_coloc_green",
            "enrichment_green_at_R", "enrichment_red_at_G",
            "n_red_fg", "n_green_fg", "n_coloc",
            "threshold_red", "threshold_green", "threshold_method",
            "costes_p_value", "costes_significant"  # New Costes metrics
        ]
        
        for metric in required_metrics:
            assert metric in metrics, f"Missing metric: {metric}"
        
        # Verify Pearson r is in valid range
        assert -1 <= metrics["pearson_r"] <= 1, f"Pearson r out of range: {metrics['pearson_r']}"
        
        # Verify Manders coefficients are in valid range
        assert 0 <= metrics["manders_m1"] <= 1, f"M1 out of range: {metrics['manders_m1']}"
        assert 0 <= metrics["manders_m2"] <= 1, f"M2 out of range: {metrics['manders_m2']}"
        
        print(f"✓ All {len(required_metrics)} required metrics present")
    
    def test_analyze_with_different_threshold_methods(self):
        """Test analyze with different threshold methods still returns Costes' p-value"""
        threshold_methods = ["otsu", "percentile", "kmeans", "costes"]
        
        for method in threshold_methods:
            with open(f"{SAMPLES_DIR}/sample_red_3d.tif", "rb") as red_file, \
                 open(f"{SAMPLES_DIR}/sample_green_3d.tif", "rb") as green_file:
                
                response = requests.post(
                    f"{BASE_URL}/api/upload/analyze",
                    files={
                        "red_channel": ("sample_red_3d.tif", red_file, "image/tiff"),
                        "green_channel": ("sample_green_3d.tif", green_file, "image/tiff")
                    },
                    data={
                        "threshold_method": method,
                        "include_volumes": "false"
                    }
                )
            
            assert response.status_code == 200, f"Failed with method {method}: {response.text}"
            data = response.json()
            metrics = data.get("metrics", {})
            
            # Costes' p-value should be present regardless of threshold method
            assert "costes_p_value" in metrics, f"costes_p_value missing with {method} threshold"
            assert "costes_significant" in metrics, f"costes_significant missing with {method} threshold"
            
            print(f"✓ Threshold method '{method}': p={metrics['costes_p_value']}, sig={metrics['costes_significant']}")
    
    def test_analyze_with_larger_sample_files(self):
        """Test analyze with larger S45Y sample files"""
        with open(f"{SAMPLES_DIR}/S45Y_R.tif", "rb") as red_file, \
             open(f"{SAMPLES_DIR}/S45Y_G.tif", "rb") as green_file:
            
            response = requests.post(
                f"{BASE_URL}/api/upload/analyze",
                files={
                    "red_channel": ("S45Y_R.tif", red_file, "image/tiff"),
                    "green_channel": ("S45Y_G.tif", green_file, "image/tiff")
                },
                data={
                    "threshold_method": "otsu",
                    "include_volumes": "false"
                },
                timeout=60  # Larger files may take longer
            )
        
        assert response.status_code == 200, f"Failed with larger files: {response.text}"
        data = response.json()
        metrics = data.get("metrics", {})
        
        assert "costes_p_value" in metrics, "costes_p_value missing with larger files"
        assert "costes_significant" in metrics, "costes_significant missing with larger files"
        
        print(f"✓ Larger files (S45Y): p={metrics['costes_p_value']}, sig={metrics['costes_significant']}")


class TestAnalysesEndpoint:
    """Tests for /api/analyses endpoint"""
    
    def test_get_analyses_list(self):
        """Test getting list of saved analyses"""
        response = requests.get(f"{BASE_URL}/api/analyses")
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list), "Should return a list"
        print(f"✓ Analyses list returned {len(data)} items")


class TestCCFAndHistograms:
    """Tests for CCF and histogram data in response"""
    
    def test_analyze_returns_ccf_data(self):
        """Test that analyze returns Van Steensel CCF data"""
        with open(f"{SAMPLES_DIR}/sample_red_3d.tif", "rb") as red_file, \
             open(f"{SAMPLES_DIR}/sample_green_3d.tif", "rb") as green_file:
            
            response = requests.post(
                f"{BASE_URL}/api/upload/analyze",
                files={
                    "red_channel": ("sample_red_3d.tif", red_file, "image/tiff"),
                    "green_channel": ("sample_green_3d.tif", green_file, "image/tiff")
                },
                data={
                    "threshold_method": "otsu",
                    "include_volumes": "false"
                }
            )
        
        assert response.status_code == 200
        data = response.json()
        
        # Verify CCF data
        assert "ccf" in data, "CCF data should be present"
        ccf = data["ccf"]
        assert "shifts" in ccf, "CCF shifts should be present"
        assert "correlations" in ccf, "CCF correlations should be present"
        assert "best_shift" in ccf, "CCF best_shift should be present"
        assert "best_correlation" in ccf, "CCF best_correlation should be present"
        
        print(f"✓ CCF data: best_shift={ccf['best_shift']}, best_corr={ccf['best_correlation']:.4f}")
    
    def test_analyze_returns_histogram_data(self):
        """Test that analyze returns histogram data"""
        with open(f"{SAMPLES_DIR}/sample_red_3d.tif", "rb") as red_file, \
             open(f"{SAMPLES_DIR}/sample_green_3d.tif", "rb") as green_file:
            
            response = requests.post(
                f"{BASE_URL}/api/upload/analyze",
                files={
                    "red_channel": ("sample_red_3d.tif", red_file, "image/tiff"),
                    "green_channel": ("sample_green_3d.tif", green_file, "image/tiff")
                },
                data={
                    "threshold_method": "otsu",
                    "include_volumes": "false"
                }
            )
        
        assert response.status_code == 200
        data = response.json()
        
        # Verify histogram data
        assert "histograms" in data, "Histogram data should be present"
        histograms = data["histograms"]
        assert "red" in histograms, "Red histogram should be present"
        assert "green" in histograms, "Green histogram should be present"
        
        print(f"✓ Histogram data present for red and green channels")


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])
