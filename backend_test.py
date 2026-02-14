import requests
import sys
import os
from datetime import datetime
import tempfile
import numpy as np
import tifffile
from io import BytesIO

class Coloc3DAPITester:
    def __init__(self, base_url="http://localhost:8000"):
        self.base_url = base_url
        self.api_url = f"{base_url}/api"
        self.tests_run = 0
        self.tests_passed = 0

    def run_test(self, name, method, endpoint, expected_status, data=None, files=None):
        """Run a single API test"""
        url = f"{self.api_url}/{endpoint}" if endpoint else f"{self.api_url}/"
        headers = {}
        
        self.tests_run += 1
        print(f"\n🔍 Testing {name}...")
        print(f"   URL: {url}")
        
        try:
            if method == 'GET':
                response = requests.get(url, headers=headers, timeout=30)
            elif method == 'POST':
                if files:
                    response = requests.post(url, data=data, files=files, headers=headers, timeout=60)
                else:
                    headers['Content-Type'] = 'application/json'
                    response = requests.post(url, json=data, headers=headers, timeout=30)
            elif method == 'DELETE':
                response = requests.delete(url, headers=headers, timeout=30)

            success = response.status_code == expected_status
            if success:
                self.tests_passed += 1
                print(f"✅ Passed - Status: {response.status_code}")
                try:
                    response_data = response.json()
                    print(f"   Response keys: {list(response_data.keys()) if isinstance(response_data, dict) else 'Non-dict response'}")
                    return True, response_data
                except:
                    return True, response.text
            else:
                print(f"❌ Failed - Expected {expected_status}, got {response.status_code}")
                try:
                    error_detail = response.json()
                    print(f"   Error: {error_detail}")
                except:
                    print(f"   Error: {response.text}")
                return False, {}

        except Exception as e:
            print(f"❌ Failed - Error: {str(e)}")
            return False, {}

    def create_test_tiff(self, shape=(10, 64, 64), channel_type="red"):
        """Create a test TIFF file for testing"""
        # Create synthetic data
        np.random.seed(42)  # For reproducible tests
        
        if channel_type == "red":
            # Create red channel with some bright spots
            data = np.random.rand(*shape) * 0.3
            # Add some bright regions - adjust for shape
            z_end = min(shape[0], 8)
            y_end = min(shape[1], 40)
            x_end = min(shape[2], 40)
            if z_end > 2 and y_end > 20 and x_end > 20:
                bright_z = z_end - 2
                bright_y = y_end - 20
                bright_x = x_end - 20
                data[2:z_end, 20:y_end, 20:x_end] = np.random.rand(bright_z, bright_y, bright_x) * 0.7 + 0.3
        else:
            # Create green channel with different pattern
            data = np.random.rand(*shape) * 0.3
            # Add some bright regions that partially overlap with red
            z_end = min(shape[0], 9)
            y_end = min(shape[1], 45)
            x_end = min(shape[2], 45)
            if z_end > 3 and y_end > 25 and x_end > 25:
                bright_z = z_end - 3
                bright_y = y_end - 25
                bright_x = x_end - 25
                data[3:z_end, 25:y_end, 25:x_end] = np.random.rand(bright_z, bright_y, bright_x) * 0.7 + 0.3
        
        # Convert to uint16 for TIFF
        data = (data * 65535).astype(np.uint16)
        
        # Save to BytesIO
        bio = BytesIO()
        tifffile.imwrite(bio, data)
        bio.seek(0)
        return bio

    def test_root_endpoint(self):
        """Test API root endpoint"""
        success, response = self.run_test(
            "API Root",
            "GET",
            "",
            200
        )
        if success:
            expected_keys = ["message", "persistence"]
            if isinstance(response, dict) and all(key in response for key in expected_keys):
                print(f"   ✓ Contains expected keys: {expected_keys}")
                print(f"   ✓ Message: {response.get('message')}")
                print(f"   ✓ Persistence: {response.get('persistence')}")
                return True
            else:
                print(f"   ❌ Missing expected keys in response")
                return False
        return False

    def test_analyses_endpoint(self):
        """Test analyses list endpoint"""
        success, response = self.run_test(
            "Get Analyses",
            "GET",
            "analyses",
            200
        )
        if success:
            if isinstance(response, list):
                print(f"   ✓ Returns list with {len(response)} analyses")
                return True
            else:
                print(f"   ❌ Expected list, got {type(response)}")
                return False
        return False

    def test_export_endpoint(self):
        """Test export endpoint"""
        success, response = self.run_test(
            "Export Analyses",
            "GET",
            "analyses/export",
            200
        )
        if success:
            if isinstance(response, dict) and "data" in response:
                print(f"   ✓ Contains 'data' key with {len(response['data'])} items")
                return True
            else:
                print(f"   ❌ Expected dict with 'data' key")
                return False
        return False

    def test_3d_stack_analysis(self):
        """Test 3D stack analysis endpoint"""
        print("\n📁 Creating test TIFF files...")
        
        try:
            red_tiff = self.create_test_tiff(channel_type="red")
            green_tiff = self.create_test_tiff(channel_type="green")
            
            files = {
                'red_channel': ('red_test.tif', red_tiff, 'image/tiff'),
                'green_channel': ('green_test.tif', green_tiff, 'image/tiff')
            }
            
            data = {
                'threshold_method': 'otsu',
                'percentile': '75.0',
                'pearson_mode': 'union_fg',
                'include_volumes': 'true',
                'max_xy_size': '256',
                'max_voxels': '1500000'
            }
            
            success, response = self.run_test(
                "3D Stack Analysis",
                "POST",
                "upload/analyze",
                200,
                data=data,
                files=files
            )
            
            if success and isinstance(response, dict):
                expected_keys = ["success", "metrics", "histograms", "scatter", "volumes", "ccf", "stack_info"]
                missing_keys = [key for key in expected_keys if key not in response]
                
                if not missing_keys:
                    print(f"   ✓ All expected keys present")
                    
                    # Check metrics
                    metrics = response.get("metrics", {})
                    metric_keys = ["pearson_r", "manders_m1", "manders_m2", "threshold_red", "threshold_green"]
                    if all(key in metrics for key in metric_keys):
                        print(f"   ✓ Metrics complete: Pearson r={metrics.get('pearson_r', 'N/A'):.4f}")
                        print(f"     Manders M1={metrics.get('manders_m1', 'N/A'):.4f}, M2={metrics.get('manders_m2', 'N/A'):.4f}")
                    else:
                        print(f"   ⚠️ Some metrics missing")
                    
                    # Check volumes
                    volumes = response.get("volumes", {})
                    if "red" in volumes and "green" in volumes:
                        print(f"   ✓ Volume data present for both channels")
                    else:
                        print(f"   ⚠️ Volume data incomplete")
                    
                    return True
                else:
                    print(f"   ❌ Missing keys: {missing_keys}")
                    return False
            else:
                return False
                
        except Exception as e:
            print(f"❌ Failed to create test files: {str(e)}")
            return False

    def test_timelapse_analysis(self):
        """Test time-lapse analysis endpoint"""
        print("\n📁 Creating test time-lapse TIFF files...")
        
        try:
            # Create time-lapse data (T, Y, X) - 5 frames
            red_tiff = self.create_test_tiff(shape=(5, 64, 64), channel_type="red")
            green_tiff = self.create_test_tiff(shape=(5, 64, 64), channel_type="green")
            
            files = {
                'red_channel': ('red_timelapse.tif', red_tiff, 'image/tiff'),
                'green_channel': ('green_timelapse.tif', green_tiff, 'image/tiff')
            }
            
            data = {
                'threshold_method': 'otsu',
                'threshold_strategy': 'per_frame',
                'pearson_mode': 'union_fg',
                'include_frames_data': 'true',
                'max_frame_dim': '512'
            }
            
            success, response = self.run_test(
                "Time-lapse Analysis",
                "POST",
                "upload/timelapse",
                200,
                data=data,
                files=files
            )
            
            if success and isinstance(response, dict):
                expected_keys = ["success", "mode", "n_frames", "frame_results", "frames_data"]
                missing_keys = [key for key in expected_keys if key not in response]
                
                if not missing_keys:
                    print(f"   ✓ All expected keys present")
                    print(f"   ✓ Mode: {response.get('mode')}")
                    print(f"   ✓ Frames processed: {response.get('n_frames')}")
                    
                    frame_results = response.get("frame_results", [])
                    if frame_results and len(frame_results) > 0:
                        print(f"   ✓ Frame results: {len(frame_results)} frames")
                        first_frame = frame_results[0]
                        if "pearson_r" in first_frame:
                            print(f"     First frame Pearson r: {first_frame['pearson_r']:.4f}")
                    
                    return True
                else:
                    print(f"   ❌ Missing keys: {missing_keys}")
                    return False
            else:
                return False
                
        except Exception as e:
            print(f"❌ Failed to create test time-lapse files: {str(e)}")
            return False

def main():
    print("🧪 Coloc3D-TL Backend API Testing")
    print("=" * 50)
    
    tester = Coloc3DAPITester()
    
    # Test basic endpoints first
    print("\n📡 Testing Basic Endpoints...")
    tester.test_root_endpoint()
    tester.test_analyses_endpoint()
    tester.test_export_endpoint()
    
    # Test analysis endpoints
    print("\n🔬 Testing Analysis Endpoints...")
    tester.test_3d_stack_analysis()
    tester.test_timelapse_analysis()
    
    # Print final results
    print("\n" + "=" * 50)
    print(f"📊 Final Results: {tester.tests_passed}/{tester.tests_run} tests passed")
    
    if tester.tests_passed == tester.tests_run:
        print("🎉 All tests passed!")
        return 0
    else:
        print("⚠️ Some tests failed - check backend logs for details")
        return 1

if __name__ == "__main__":
    sys.exit(main())